"""The web UI (`orchestrator-ui`): the state of the problems in the browser, on this machine.

The package imports the core, the core doesn't know about it. View only: it writes nothing
into the problems, doesn't call the model and doesn't go to the network. Its dependencies
are the extra `.[web]`.
"""
