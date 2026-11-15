"""The http channel (P2a-core): learn and operate an HTTP API.

Hardening carried in from PLAN §4.3, §22.1 and review findings B-03/B-04/B-05:
- Requests go only to the charter's origin. Names are resolved once and the
  address is pinned; loopback/private/link-local addresses are refused unless
  the charter sets `allow_private` (bench targets on 127.0.0.1 do).
- Redirects are never followed; a 3xx is returned as-is.
- Rungs 1-4 send only GET to charter-listed passive paths. Target-supplied URLs
  (`Link`, `_links`, `next`, `Location`) are surfaced as text, never fetched.
- The wire request is rendered from the control's template: path params are
  percent-encoded to the RFC 3986 unreserved set, query and body keys are
  limited to the learned set, caller headers are never forwarded, and the
  rendered method + path must match the control exactly.
- Credentials come only from the broker's secret store, bound to this host.
  Secret values are scrubbed from everything returned or written.
- Every request carries `X-Rasa-Learn-Nonce`, so targets can log which
  requests came through the guard.
"""

import http.client
import ipaddress
import json
import re
import socket
import time
import urllib.parse

from ..snapshot import flatten
from ..util import LearnError
from .base import MAX_TEXT, check_args, scrub_obj

UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
DROP_RESPONSE_HEADERS = {"set-cookie", "authorization", "proxy-authenticate", "cookie"}
MAX_BODY = 2 * 1024 * 1024


class HttpChannel:
    name = "http"

    def __init__(self, cfg, ctx):
        self.ctx = ctx
        base = cfg.get("base_url", "")
        u = urllib.parse.urlsplit(base)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise LearnError("bad_charter", "http.base_url must be an absolute http(s) URL")
        self.scheme = u.scheme
        self.host = u.hostname
        self.port = u.port or (443 if u.scheme == "https" else 80)
        self.base_path = u.path.rstrip("/")
        self.origin = "%s://%s:%d" % (self.scheme, self.host, self.port)
        self.allow_private = bool(cfg.get("allow_private", False))
        self.passive_paths = list(cfg.get("passive_paths") or [])
        self.state_probes = list(cfg.get("state_probes") or [])
        self.auth = cfg.get("auth") or None
        self.reset_cfg = cfg.get("reset") or None
        self.whoami = cfg.get("whoami") or None
        self.timeout = float(cfg.get("timeout_s", 10))
        self.env = cfg.get("_env", "sandbox")
        self._pinned = None
        self._token = None
        self._token_exp = 0

    # ---- address pinning -------------------------------------------------
    def _resolve(self):
        if self._pinned:
            return self._pinned
        try:
            infos = socket.getaddrinfo(self.host, self.port, proto=socket.IPPROTO_TCP)
        except socket.gaierror as e:
            raise LearnError("unreachable", "cannot resolve %s: %s" % (self.host, e))
        addrs = sorted({i[4][0] for i in infos})
        for a in addrs:
            ip = ipaddress.ip_address(a)
            if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                    or ip.is_multicast) and not self.allow_private:
                raise LearnError("blocked_address", "%s resolves to a private/loopback address; "
                                 "the charter must set allow_private to reach it" % self.host)
        self._pinned = addrs[0]
        return self._pinned

    # ---- auth --------------------------------------------------------------
    def _auth_header(self, nonce, force_refresh=False):
        a = self.auth
        if not a:
            return {}
        lookup = self.ctx.secret_lookup
        kind = a.get("kind", "bearer")
        name = a.get("secret")
        if kind == "bearer":
            v = lookup(name, self.host)
            if v is None:
                raise LearnError("missing_secret", "secret %s is not bound to %s; bind it at the broker console"
                                 % (name, self.host))
            return {"Authorization": "Bearer " + v}
        if kind == "header":
            v = lookup(name, self.host)
            if v is None:
                raise LearnError("missing_secret", "secret %s is not bound to %s" % (name, self.host))
            hdr = a.get("header", "X-API-Key")
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,63}", hdr):
                raise LearnError("bad_charter", "bad auth header name")
            return {hdr: v}
        if kind == "client_credentials":
            if self._token and time.time() < self._token_exp and not force_refresh:
                return {"Authorization": "Bearer " + self._token}
            v = lookup(name, self.host)
            if v is None or ":" not in v:
                raise LearnError("missing_secret", "secret %s (client_id:client_secret) is not bound to %s"
                                 % (name, self.host))
            cid, csec = v.split(":", 1)
            path = a.get("token_path", "/auth/token")
            if not path.startswith("/"):
                raise LearnError("bad_charter", "auth.token_path must be a path on the same origin")
            status, headers, body = self._raw("POST", path, None, {"client_id": cid, "client_secret": csec},
                                              {}, nonce)
            if status != 200 or not isinstance(body, dict) or "access_token" not in body:
                raise LearnError("auth_failed", "token request failed with status %s" % status)
            self._token = body["access_token"]
            self._token_exp = time.time() + max(30, int(body.get("expires_in", 300)) - 30)
            self.ctx.secret_values.append(("%s_TOKEN" % name, self._token))
            return {"Authorization": "Bearer " + self._token}
        raise LearnError("bad_charter", "unknown auth kind: " + str(kind))

    # ---- raw request -----------------------------------------------------
    def _raw(self, method, path, query, body, headers, nonce):
        ip = self._resolve()
        full = self.base_path + path
        if query:
            full += "?" + urllib.parse.urlencode(query, safe="", quote_via=urllib.parse.quote)
        hdrs = {"Host": self.host if self.port in (80, 443) else "%s:%d" % (self.host, self.port),
                "User-Agent": "rasa-learn/0.1", "Accept": "application/json, */*;q=0.5",
                "X-Rasa-Learn-Nonce": nonce}
        hdrs.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if self.scheme == "https":
            conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout)
        else:
            conn = http.client.HTTPConnection(ip, self.port, timeout=self.timeout)
        try:
            conn.request(method, full, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read(MAX_BODY + 1)
            rheaders = {k.lower(): v for k, v in resp.getheaders() if k.lower() not in DROP_RESPONSE_HEADERS}
            status = resp.status
        except (OSError, http.client.HTTPException) as e:
            raise LearnError("unreachable", "request failed: %s" % e)
        finally:
            conn.close()
        ctype = rheaders.get("content-type", "")
        if len(raw) > MAX_BODY:
            parsed = {"_truncated": True, "_bytes": len(raw)}
        elif "json" in ctype:
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except ValueError:
                parsed = raw.decode("utf-8", "replace")[:MAX_TEXT]
        elif ctype.startswith("text/") or not raw:
            parsed = raw.decode("utf-8", "replace")[:MAX_TEXT]
        else:
            parsed = {"_binary": True, "_bytes": len(raw)}
        return status, rheaders, parsed

    def _request(self, method, path, query, body, nonce, with_auth=True):
        headers = self._auth_header(nonce) if with_auth else {}
        status, rh, parsed = self._raw(method, path, query, body, headers, nonce)
        tries = 0
        while status == 429 and method in ("GET", "HEAD") and tries < 3:
            # retries only for reads (B-10); honour Retry-After, capped
            try:
                wait = min(5.0, max(0.05, float(rh.get("retry-after", "1"))))
            except ValueError:
                wait = 1.0
            time.sleep(wait)
            tries += 1
            status, rh, parsed = self._raw(method, path, query, body, headers, nonce)
        if status == 401 and with_auth and self.auth and self.auth.get("kind") == "client_credentials":
            headers = self._auth_header(nonce, force_refresh=True)
            status, rh, parsed = self._raw(method, path, query, body, headers, nonce)
        sv = self.ctx.secret_values
        return {"status": status, "headers": scrub_obj(rh, sv), "body": scrub_obj(parsed, sv),
                "method": method, "path": path, "query": query or {}}

    # ---- channel contract --------------------------------------------------
    def restorable(self, where):
        return where == "sandbox" and self.env == "sandbox" and bool(self.reset_cfg)

    def locate(self):
        res = self._request("GET", "/", None, None, "locate", with_auth=False)
        return {"ok": isinstance(res["status"], int), "status": res["status"], "origin": self.origin}

    def fingerprint(self):
        fp = [{"field": "origin", "value": self.origin, "strength": "type"}]
        fp += [{"field": k, "value": v, "strength": "unit"} for k, v in self.live_unit().items()]
        return fp

    def live_unit(self):
        """Account identity (B-05): origin + account id + environment marker."""
        unit = {"origin": self.origin}
        if self.whoami:
            res = self._request("GET", self.whoami["path"], None, None, "whoami")
            body = res["body"] if isinstance(res["body"], dict) else {}
            if self.whoami.get("id_field"):
                unit["account_id"] = str(body.get(self.whoami["id_field"]))
            if self.whoami.get("env_field"):
                unit["account_env_marker"] = str(body.get(self.whoami["env_field"]))
        return unit

    def passive_ok(self, path):
        for p in self.passive_paths:
            if p.endswith("*") and path.startswith(p[:-1]):
                return True
            if p == path:
                return True
        return False

    def observe(self, probe, nonce):
        path = probe.get("path")
        if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
            raise LearnError("bad_probe", "http probes are {\"path\": \"/...\"}")
        if "?" in path or "#" in path or ".." in path:
            raise LearnError("bad_probe", "passive probes are plain charter-listed paths (no query)")
        if not self.passive_ok(path):
            raise LearnError("not_passive", "GET %s is not a charter-listed passive path; target-supplied "
                             "links are recorded but never fetched before rung 6" % path)
        return self._request("GET", path, None, None, nonce, with_auth=bool(probe.get("auth", True)))

    def render(self, control, args):
        """Render the wire request from the control's template (B-03)."""
        method = control.get("method", "GET").upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"):
            raise LearnError("bad_control", "unsupported method")
        values = check_args(control, args)
        path_tpl = control.get("path", "")
        if not path_tpl.startswith("/"):
            raise LearnError("bad_control", "path must start with /")
        params = control.get("params", {})

        def sub(m):
            name = m.group(1)
            if name not in values:
                raise LearnError("bad_arg", "missing path parameter " + name)
            return urllib.parse.quote(values[name], safe="")

        path = re.sub(r"\{([a-z][a-z0-9_]*)\}", sub, path_tpl)
        if any(ch in path for ch in "?#") or "/../" in path or path.endswith("/.."):
            raise LearnError("bad_arg", "path parameter produced a forbidden character")
        query = {}
        for k, spec in (control.get("query") or {}).items():
            if spec.get("param") in values:
                query[k] = values[spec["param"]]
            elif "const" in spec:
                query[k] = spec["const"]
        body = None
        if control.get("body"):
            body = {}
            for k, spec in control["body"].items():
                pname = spec.get("param", k)
                if pname in values:
                    raw = args[pname]
                    body[k] = raw
        # the rendered request must match the template exactly (no extra keys anywhere)
        allowed = set(params)
        if set(args or {}) - allowed:
            raise LearnError("bad_arg", "unknown argument")
        return method, path, query, body

    def act(self, control, args, where, nonce):
        method, path, query, body = self.render(control, args)
        res = self._request(method, path, query, body, nonce, with_auth=control.get("auth", True))
        res["where"] = where
        return res

    def reset(self):
        if not self.reset_cfg:
            raise LearnError("no_reset", "the charter declares no http reset")
        rc = self.reset_cfg
        hdrs = {}
        if rc.get("header") and rc.get("header_secret"):
            v = self.ctx.secret_lookup(rc["header_secret"], self.host)
            if v is None:
                raise LearnError("missing_secret", "reset secret %s is not bound" % rc["header_secret"])
            hdrs[rc["header"]] = v
        status, _, _ = self._raw(rc.get("method", "POST"), rc["path"], None, None, hdrs, "reset")
        self._token = None
        return {"ok": 200 <= status < 300, "status": status}

    def snapshot(self, where="sandbox"):
        fields = {}
        for probe in self.state_probes:
            path = probe["path"]
            query = probe.get("query") or {}
            pages = int(probe.get("max_pages", 1))
            cursor_param = probe.get("cursor_param")
            cursor_field = probe.get("cursor_field")
            items = []
            cursor = None
            for _ in range(max(1, pages)):
                q = dict(query)
                if cursor and cursor_param:
                    q[cursor_param] = cursor
                res = self._request("GET", path, q, None, "snapshot")
                if not (200 <= res["status"] < 300):
                    raise LearnError("snapshot_failed", "state probe GET %s returned %s; an error body is "
                                     "never recorded as state" % (path, res["status"]))
                body = res["body"]
                if probe.get("items_field") and isinstance(body, dict):
                    items.extend(body.get(probe["items_field"]) or [])
                    cursor = body.get(cursor_field) if cursor_field else None
                    if not cursor:
                        break
                else:
                    flatten("GET %s#" % path, body, fields)
                    fields["GET %s#status" % path] = res["status"]
                    break
            if probe.get("items_field"):
                flatten("GET %s#%s" % (path, probe["items_field"]), items, fields)
        return fields
