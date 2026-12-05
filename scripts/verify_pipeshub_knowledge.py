"""Native KB/upload/reader ACL verification on an operator-owned test instance.

stdin JSON: base_url,owner_token,reader_token,reader_user_id. reader_user_id is
the upstream document-store account id, not a platform id or graph id. Creates
one private random KB and one synthetic file, removes only that KB in finally.
Does not index, embed, query, create users or change any existing KB. Credentials
stay in memory. stdout contains only checks/counts; do not use shared-prod admin
credentials. No Docker operations or implicit write retries occur here.
"""

import json
import sys
from uuid import uuid4

from agentic_rag.providers.pipeshub_knowledge import (
    KnowledgeApiError,
    PipesHubKnowledgeClient,
)


def require(condition):
    """Fail without exposing tokens, document contents or upstream response bodies."""
    if not condition:
        raise AssertionError("Knowledge API acceptance condition failed")


def verify(config, checks):
    """Exercise one explicit owner and one denied/granted/revoked real reader."""
    require(
        type(config) is dict
        and set(config) == {"base_url", "owner_token", "reader_token", "reader_user_id"}
    )
    require(all(isinstance(value, str) and value for value in config.values()))
    client = PipesHubKnowledgeClient(config["base_url"])
    owner, reader = config["owner_token"], config["reader_token"]
    kb = None
    try:
        kb = client.create_knowledge_base(
            owner, "NEX publication acceptance " + uuid4().hex
        )
        checks["private_kb_created"] = client.get_knowledge_base(owner, kb)["id"] == kb

        def denied():
            try:
                client.get_knowledge_base(reader, kb)
            except KnowledgeApiError as error:
                require(error.code in {"http_403", "http_404"})
                return True
            return False

        require(denied())
        checks["other_user_denied"] = True
        record = client.upload_text(
            owner,
            kb,
            "NEX-" + uuid4().hex + ".txt",
            "Synthetic cleaned financial disclosure: revenue 1234.50 CNY. Source originals remain in the data platform.",
        )
        checks["real_upload_transport_accepted"] = bool(record.record_id)
        require(
            client.get_record(owner, record.record_id)["record"]["id"]
            == record.record_id
        )
        checks["record_identity_confirmed"] = True
        client.grant_reader(owner, kb, config["reader_user_id"])
        metadata = client.get_knowledge_base(reader, kb)
        require(metadata["id"] == kb and metadata["userRole"] == "READER")
        checks["reader_grant_reaches_native_acl"] = True
        client.revoke_reader(owner, kb, config["reader_user_id"])
        require(denied())
        checks["revoked_user_denied"] = True
        client.delete_record(owner, record.record_id)
        checks["record_delete_accepted"] = True
    finally:
        try:
            if kb is not None:
                checks["only_new_kb_deleted"] = False
                client.delete_knowledge_base(owner, kb)
                checks["only_new_kb_deleted"] = True
        finally:
            client.close()


if __name__ == "__main__":
    checks = {}
    try:
        require(len(sys.argv) == 1)
        verify(json.loads(sys.stdin.readline()), checks)
    except Exception as error:  # noqa: BLE001 - no private upstream diagnostics
        checks["completed"] = False
        error_type = type(error).__name__
    else:
        checks["completed"] = True
        error_type = None
    report = {"passed": all(checks.values()), "checks": checks}
    if error_type:
        report["error_type"] = error_type
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
