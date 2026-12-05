"""Versioned evaluation drafts and immutable cohorts for live and scheduled execution."""

from dataclasses import asdict


class DatasetConflict(ValueError):
    """Reload a changed draft, or fork a dataset already used for execution."""


class EvaluationDatasets:
    """Serialize draft edits and freeze against the same dataset lock.

    Existing traces also freeze historical datasets, including traces belonging
    to another operator in the tenant. Forking copies cases under new identities
    and retains parent lineage, without copying traces, scores or model usage.
    """

    def __init__(self, database, service):
        self.db, self.service = database, service
        database.execute("""CREATE TABLE IF NOT EXISTS evaluation_dataset_control (
            dataset_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,revision INTEGER NOT NULL,
            frozen INTEGER NOT NULL,parent_id TEXT)""")

    def state(self, principal, dataset_id):
        self.service.list_cases(principal, dataset_id=dataset_id)
        try:
            row = self.db.fetch_one(
                "SELECT revision,frozen,parent_id FROM evaluation_dataset_control WHERE tenant_id=? AND dataset_id=?",
                (principal.tenant_id, dataset_id),
            )
            result = dict(row)
        except KeyError:
            result = {"revision": 0, "frozen": False, "parent_id": None}
        traces = self.db.fetch_one(
            "SELECT COUNT(*) count FROM trace_runs t JOIN evaluation_cases c ON c.id=t.case_id AND c.tenant_id=t.tenant_id WHERE c.tenant_id=? AND c.dataset_id=?",
            (principal.tenant_id, dataset_id),
        )
        result["frozen"] = bool(result["frozen"] or traces["count"])
        return result

    def list(self, principal):
        """Return real draft state alongside each existing dataset version."""
        return [
            {**asdict(item), **self.state(principal, item.id)}
            for item in self.service.list_datasets(principal)
        ]

    def _save_state(
        self, principal, dataset_id, previous, *, frozen=False, parent_id=None
    ):
        self.db.execute(
            "INSERT INTO evaluation_dataset_control VALUES (?,?,?,?,?) ON CONFLICT(dataset_id) DO UPDATE SET revision=excluded.revision,frozen=excluded.frozen",
            (
                dataset_id,
                principal.tenant_id,
                previous["revision"] + 1,
                int(frozen),
                parent_id,
            ),
        )

    def create(self, principal, **fields):
        with self.db.document_transaction(
            principal.tenant_id, "evaluation-dataset-versions"
        ):
            if any(
                item.name == fields["name"] and item.version == fields["version"]
                for item in self.service.list_datasets(principal)
            ):
                raise DatasetConflict("This dataset name and version already exist")
            return self.service.create_dataset(principal, **fields)

    def add_case(self, principal, *, dataset_id, **fields):
        """Append only to an editable draft; preserve every frozen reference answer."""
        with self.db.document_transaction(
            principal.tenant_id, "evaluation-dataset:" + dataset_id
        ):
            state = self.state(principal, dataset_id)
            if state["frozen"]:
                raise DatasetConflict(
                    "Dataset is frozen; copy a new version before editing"
                )
            case = self.service.add_case(principal, dataset_id=dataset_id, **fields)
            self._save_state(principal, dataset_id, state)
            return case

    def edit_case(self, principal, dataset_id, case_id, revision, **fields):
        """Replace a draft case under CAS; foreign cases cannot be moved into a dataset."""
        with self.db.document_transaction(
            principal.tenant_id, "evaluation-dataset:" + dataset_id
        ):
            state = self.state(principal, dataset_id)
            if state["frozen"] or state["revision"] != revision:
                raise DatasetConflict(
                    "Dataset is frozen or changed; reload or fork before editing"
                )
            case = self.service.update_case(
                principal, case_id, dataset_id=dataset_id, **fields
            )
            self._save_state(principal, dataset_id, state)
            return case

    def freeze(self, principal, dataset_id, *, max_cases=50):
        """Freeze one nonempty bounded cohort before the first model call or task save."""
        with self.db.document_transaction(
            principal.tenant_id, "evaluation-dataset:" + dataset_id
        ):
            cases = self.service.list_cases(principal, dataset_id=dataset_id)
            if not 1 <= len(cases) <= min(max_cases, 50):
                raise ValueError(
                    f"Evaluation requires between one and {min(max_cases, 50)} cases"
                )
            state = self.state(principal, dataset_id)
            if not state["frozen"]:
                self._save_state(principal, dataset_id, state, frozen=True)
            return cases

    def record_trace(self, principal, trace):
        """Serialize imported traces with draft edits; a stored trace freezes its references."""
        case = self.service.get_case(principal, trace.case_id)
        with self.db.document_transaction(
            principal.tenant_id, "evaluation-dataset:" + case.dataset_id
        ):
            state = self.state(principal, case.dataset_id)
            saved = self.service.record_trace(principal, trace)
            if not state["frozen"]:
                self._save_state(principal, case.dataset_id, state, frozen=True)
            return saved

    def fork(self, principal, dataset_id, version):
        """Create an independent editable next version and copy exact reference metadata."""
        with self.db.document_transaction(
            principal.tenant_id, "evaluation-dataset:" + dataset_id
        ):
            datasets = self.service.list_datasets(principal)
            original = next((item for item in datasets if item.id == dataset_id), None)
            if original is None:
                raise KeyError("Dataset not found")
            if version <= max(
                item.version for item in datasets if item.name == original.name
            ):
                raise DatasetConflict(
                    "New version must exceed existing versions of this dataset"
                )
            cases = self.service.list_cases(principal, dataset_id=dataset_id)
            if len(cases) > 50:
                raise ValueError("Fork supports up to fifty cases")
            copied = self.create(
                principal,
                name=original.name,
                version=version,
                description=original.description,
            )
            for case in cases:
                self.service.add_case(
                    principal,
                    dataset_id=copied.id,
                    prompt=case.prompt,
                    expected_answer=case.expected_answer,
                    expected_evidence_ids=case.expected_evidence_ids,
                    metadata=case.metadata,
                )
            self._save_state(
                principal, copied.id, {"revision": 0}, parent_id=dataset_id
            )
            return {**asdict(copied), **self.state(principal, copied.id)}
