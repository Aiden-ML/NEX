"""Bridge authorized Subagent definitions to native same-application children."""

import json


class NativeDelegation:
    """Keep definitions, tools and invocation receipts scoped to one parent turn."""

    def __init__(self, service, principal, declarations):
        self.service, self.principal, self.declarations = (
            service,
            principal,
            declarations,
        )
        self.children = {}
        self.evidence = []
        self.instruction = (
            "\nAvailable Subagents (JSON):\n"
            + json.dumps(
                [
                    {"id": item.id, "name": item.name, "description": item.description}
                    for item in declarations
                ],
                ensure_ascii=False,
            )
            + "\nDelegate matching tasks with call_subagent; use the returned result and report failures honestly."
        )

    def register(self, fast, trace_sink):
        """Register saved children before the parent's FastAgent application starts."""
        for declaration in self.declarations:
            agent = self.service.models.agent(
                self.principal, declaration.model_connection_id
            )
            self.children[declaration.id] = agent.register_native(
                fast, declaration.runtime_name, declaration.instruction, self.principal
            )

        async def invoke(declaration, task):
            return await self.children[declaration.id].invoke(task)

        def collect(execution):
            self.evidence.extend(execution.response.evidence)

        return (
            self.service.tool(
                self.principal, self.declarations, trace_sink, invoke, collect
            ),
        )

    async def bind(self, application, context):
        """Resolve child agents and endpoints after application startup, before inference."""
        for child in self.children.values():
            await child.bind(application, context)
