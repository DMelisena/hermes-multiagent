"""wa-multiagent plugin: route inbound WhatsApp senders to per-profile agents.

The pre_gateway_dispatch hook intercepts WhatsApp messages, looks up the
sender's lane in router.yaml, and — on a match — runs that profile as a
subprocess and replies through the bridge. No bridge.js patching, no pollers.
"""


def register(context):
    from . import router
    context.register_hook("pre_gateway_dispatch", router.pre_gateway_dispatch)
