"""v1 staging boundary. No SharePoint credentials or file access in the client."""
from approval_api import Stop

def capabilities():
    # No trusted host adapter is installed in this release. Never use client claims.
    return {"protocol":1, "state":"archive_service_pending","can_submit":False}

def require_stage(*, tenant, applicant, definition, request_id, confirmation, hashes):
    """Future host must authenticate the employee, match the Feishu binding and
    verify durable staging of these exact files before returning successfully.
    Do not trust any local manifest, receipt flag or URL supplied by the caller.
    """
    raise Stop("财务归档服务尚未接通，本次未提交。无需更换 SharePoint 账号。")
