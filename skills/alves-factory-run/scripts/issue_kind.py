"""Factory record kinds, shared by every implementation entry point."""

AUDIT_LABEL = "factory:ux-audit"
AUDIT_MARKER = "<!-- alves-factory:ux-audit -->"


def is_audit(issue):
    labels = issue.get("labels") or []
    if isinstance(labels, dict):
        labels = labels.get("nodes", [])
    names = [label.get("name", "") if isinstance(label, dict) else label for label in labels]
    return (AUDIT_LABEL in [name.casefold() for name in names]
            or AUDIT_MARKER in (issue.get("description") or ""))


def require_implementation(issue):
    if is_audit(issue):
        raise ValueError(f"{issue.get('identifier', 'ticket')} is an Audit ticket; use ux-validation, "
                         "not the implementation lifecycle")
    return issue
