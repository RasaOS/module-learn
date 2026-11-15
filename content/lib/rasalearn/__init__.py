"""rasalearn — the runtime of the RasaOS module `rasa.module.learn`.

The learner teaches itself to operate a target (a CLI, an HTTP API, and later
web UIs, devices and desktop apps) by climbing an evidence-gated ladder, and
writes what it learns into a per-target *brain* (a `domain` Element with shape
`learned`). Every graduated brain is exposed through the *bridge*: deterministic
access for human operators, AI agents, services and automations, with no AI in
the request loop and the same guard on every call.

Trust model (PLAN §2): the model only proposes. The *broker* — started by the
human in their own terminal — is the only writer of brain state, owns the
channels, holds the signing keys, and asks the human to approve risky steps in
its own console.

Pure Python 3 standard library.
"""

__version__ = "0.1.0"
SCHEMA = "rasa.module.learn/0.1"
