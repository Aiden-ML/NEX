import unittest

from agentic_rag.contracts import Principal, ToolTrace
from agentic_rag.evaluation.contracts import QualityGate, TraceStep, TraceStepKind
from agentic_rag.evaluation.service import EvaluationService, TraceCollector
from agentic_rag.evaluation.store import InMemoryEvaluationStore


class EvaluationPlatformTests(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryEvaluationStore()
        self.service = EvaluationService(self.store)
        self.principal = Principal("tenant-a", "user-a")

    def test_financial_citations_and_signed_correctness_are_scored_independently(self):
        dataset = self.service.create_dataset(self.principal, name="Finance", version=1)
        case = self.service.add_case(
            self.principal,
            dataset_id=dataset.id,
            prompt="What is profit?",
            expected_answer="Profit is -100 CNY",
            expected_evidence_ids=("finance-proof",),
        )
        collector = TraceCollector(
            tenant_id=self.principal.tenant_id,
            case_id=case.id,
            target_version="candidate",
            prompt=case.prompt,
        )
        collector.add_tool_trace(
            ToolTrace("financial_analysis", {}, "success", ("finance-proof",))
        )
        collector.add_generation_step(
            input=None,
            output="Profit is 100 CNY",
            cited_evidence_ids=("finance-proof",),
        )
        trace = self.service.record_trace(
            self.principal, collector.finish(answer="Profit is 100 CNY")
        )
        run = self.service.evaluate_dataset(
            self.principal,
            dataset_id=dataset.id,
            target_version="candidate",
            trace_ids=(trace.id,),
            gate=QualityGate("check", {"correctness": 0.9}),
        )
        metrics = {metric.name: metric.value for metric in run.metrics}
        self.assertEqual(metrics["citation_precision"], 1)
        self.assertEqual(metrics["correctness"], 0)
        self.assertFalse(run.passed)

    def test_full_chain_trace_is_scored_and_gated(self):
        dataset = self.service.create_dataset(
            self.principal,
            name="差旅问答回归集",
            version=1,
            description="检索、引用和回答的最小回归集",
        )
        case = self.service.add_case(
            self.principal,
            dataset_id=dataset.id,
            prompt="差旅报销需要什么？",
            expected_answer="差旅报销需要发票。",
            expected_evidence_ids=("doc-1",),
            metadata={"business_domain": "expense"},
        )
        collector = TraceCollector(
            tenant_id="tenant-a",
            case_id=case.id,
            target_version="agent-v1",
            prompt=case.prompt,
        )
        collector.add_step(
            TraceStep(
                id="agent-step",
                kind=TraceStepKind.AGENT,
                name="task_identification",
                input=case.prompt,
                output={"intent": "policy_qa", "needs_retrieval": True},
                latency_ms=1.2,
            )
        )
        collector.add_step(
            TraceStep(
                id="retrieval-step",
                kind=TraceStepKind.RETRIEVAL,
                name="rag_search",
                input={"query": case.prompt, "limit": 5},
                output={"status": "success"},
                retrieved_evidence_ids=("doc-1", "doc-2"),
                latency_ms=12.5,
            )
        )
        collector.add_generation_step(
            input={"model": "test-model"},
            output="差旅报销需要发票。 [报销制度]",
            cited_evidence_ids=("doc-1",),
            latency_ms=20.0,
            prompt_tokens=100,
            completion_tokens=20,
            cost_usd=0.001,
        )
        trace = self.service.record_trace(
            self.principal,
            collector.finish(
                answer="差旅报销需要发票。",
                latency_ms=40.0,
                prompt_tokens=100,
                completion_tokens=20,
                cost_usd=0.001,
            ),
        )

        run = self.service.evaluate_dataset(
            self.principal,
            dataset_id=dataset.id,
            target_version="agent-v1",
            gate=QualityGate(
                name="release-gate",
                minimums={
                    "recall_at_k": 1.0,
                    "citation_precision": 1.0,
                    "correctness": 0.8,
                },
            ),
        )
        values = {metric.name: metric.value for metric in run.metrics}

        self.assertEqual(run.trace_ids, (trace.id,))
        self.assertTrue(run.passed)
        self.assertEqual(values["recall_at_k"], 1.0)
        self.assertEqual(values["citation_precision"], 1.0)
        self.assertEqual(values["latency_ms"], 40.0)
        self.assertEqual(values["prompt_tokens"], 100.0)
        unavailable = self.service.evaluate_dataset(
            self.principal,
            dataset_id=dataset.id,
            target_version="agent-v1",
            trace_ids=(trace.id,),
            gate=QualityGate("unknown metric", {"judge_score": 0.0}),
        )
        self.assertFalse(unavailable.passed)
        with self.assertRaisesRegex(ValueError, "only one trace per case"):
            self.service.evaluate_dataset(
                self.principal,
                dataset_id=dataset.id,
                target_version="agent-v1",
                trace_ids=(trace.id, trace.id),
            )

    def test_tool_trace_preserves_full_chain_observations(self):
        dataset = self.service.create_dataset(self.principal, name="trace", version=1)
        case = self.service.add_case(
            self.principal, dataset_id=dataset.id, prompt="查制度"
        )
        collector = TraceCollector(
            tenant_id="tenant-a",
            case_id=case.id,
            target_version="v1",
            prompt=case.prompt,
        )
        collector.add_tool_trace(
            ToolTrace(
                tool_name="rag_search",
                input={"query": "查制度", "limit": 3},
                status="success",
                evidence_ids=("doc-1",),
                latency_ms=8.0,
                metadata={"result_count": 1},
            )
        )
        trace = collector.finish(answer="没有足够信息")
        self.assertEqual(trace.steps[0].kind, TraceStepKind.RETRIEVAL)
        self.assertEqual(trace.steps[0].latency_ms, 8.0)
        self.assertEqual(trace.steps[0].metadata["result_count"], 1)

    def test_tenant_isolation_and_human_review(self):
        dataset = self.service.create_dataset(self.principal, name="review", version=1)
        case = self.service.add_case(
            self.principal, dataset_id=dataset.id, prompt="问题"
        )
        trace = TraceCollector(
            tenant_id="tenant-a",
            case_id=case.id,
            target_version="v1",
            prompt=case.prompt,
        ).finish(answer="答案")
        self.service.record_trace(self.principal, trace)

        with self.assertRaises(PermissionError):
            self.service.submit_human_review(
                Principal("tenant-b", "reviewer-b"),
                trace_id=trace.id,
                reviewer_id="reviewer-b",
                label="incorrect",
            )

        review = self.service.submit_human_review(
            self.principal,
            trace_id=trace.id,
            reviewer_id="reviewer-a",
            label="correct",
            comment="证据和结论一致",
        )
        self.assertEqual(self.store.reviews[review.id].label, "correct")
        self.assertEqual(
            self.service.list_human_reviews(self.principal, trace.id), [review]
        )
        with self.assertRaises(PermissionError):
            self.service.list_human_reviews(
                Principal("tenant-b", "reviewer-b"), trace.id
            )


if __name__ == "__main__":
    unittest.main()
