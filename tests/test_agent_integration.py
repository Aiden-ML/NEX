import unittest

from agentic_rag.agent.fast_agent import build_fast_agent, build_platform_agent
from agentic_rag.contracts import Principal


class AgentIntegrationTests(unittest.TestCase):
    def test_rag_tool_is_registered_on_fast_agent(self):
        agent = build_fast_agent(
            retriever=object(),
            principal=Principal("tenant-1", "user-1"),
            model="test-model",
        )

        self.assertIn("rag_agent", agent.agents)

    def test_platform_agent_requires_finrobot_dependencies(self):
        with self.assertRaises(ValueError):
            build_platform_agent(
                retriever=object(),
                principal=Principal("tenant-1", "user-1"),
                finrobot_service=object(),
            )


if __name__ == "__main__":
    unittest.main()
