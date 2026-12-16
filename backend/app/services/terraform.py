"""Safe Terraform workflow: generate -> validate -> plan -> (human approval) -> apply.

* Templates are copied into an isolated per-run directory; only variables declared in the
  template's variables.tf are accepted, and values are type/format checked.
* `apply` is impossible unless the run was planned, approved by an authorised user, the saved
  plan file is unchanged (sha256), and TERRAFORM_APPLY_ENABLED=true is set on the server.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from ..config import get_settings

VAR_BLOCK = re.compile(r'variable\s+"([A-Za-z0-9_]+)"\s*\{(.*?)\n\}', re.S)
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:/@,=+\- ]{0,200}$")


class TerraformError(Exception):
    pass


def templates_dir() -> Path:
    p = Path(get_settings().terraform_templates_dir)
    if not p.is_absolute():
        p = (Path(__file__).resolve().parents[2] / p).resolve()
    return p


def list_templates() -> list[dict]:
    root = templates_dir()
    out = []
    if not root.exists():
        return out
    for d in sorted(root.iterdir()):
        if d.is_dir() and (d / "main.tf").exists() and not d.name.startswith((".", "_")):
            readme = (d / "README.md").read_text() if (d / "README.md").exists() else ""
            out.append({"name": d.name, "description": readme.splitlines()[0].lstrip("# ") if readme else d.name,
                        "variables": parse_variables(d)})
    return out


def parse_variables(d: Path) -> list[dict]:
    vf = d / "variables.tf"
    if not vf.exists():
        return []
    out = []
    for name, body in VAR_BLOCK.findall(vf.read_text()):
        typ = re.search(r"type\s*=\s*([a-z]+)", body)
        desc = re.search(r'description\s*=\s*"([^"]*)"', body)
        default = re.search(r"default\s*=\s*(.+)", body)
        out.append({"name": name, "type": typ.group(1) if typ else "string",
                    "description": desc.group(1) if desc else "",
                    "default": default.group(1).strip().strip('"') if default else None,
                    "required": default is None})
    return out


def validate_variables(template: str, variables: dict) -> dict:
    root = templates_dir() / template
    if not re.fullmatch(r"[a-z0-9\-]+", template) or not root.is_dir():
        raise TerraformError(f"Unknown template '{template}'")
    declared = {v["name"]: v for v in parse_variables(root)}
    unknown = set(variables) - set(declared)
    if unknown:
        raise TerraformError(f"Unknown variables: {', '.join(sorted(unknown))}")
    missing = [n for n, v in declared.items() if v["required"] and n not in variables]
    if missing:
        raise TerraformError(f"Missing required variables: {', '.join(missing)}")
    clean = {}
    for k, v in variables.items():
        typ = declared[k]["type"]
        if typ == "number":
            try:
                clean[k] = float(v) if "." in str(v) else int(v)
            except (TypeError, ValueError):
                raise TerraformError(f"Variable '{k}' must be a number")
        elif typ == "bool":
            if str(v).lower() not in ("true", "false"):
                raise TerraformError(f"Variable '{k}' must be true/false")
            clean[k] = str(v).lower() == "true"
        elif typ in ("list", "map"):
            if not isinstance(v, (list, dict)):
                raise TerraformError(f"Variable '{k}' must be a {typ}")
            clean[k] = v
        else:
            if not isinstance(v, str) or not SAFE_VALUE.match(v):
                raise TerraformError(f"Variable '{k}' contains disallowed characters")
            clean[k] = v
    return clean


def run_dir(run_id: int) -> Path:
    return Path(get_settings().terraform_workdir) / f"run-{run_id}"


def prepare(run_id: int, template: str, variables: dict) -> Path:
    dst = run_dir(run_id)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(templates_dir() / template, dst)
    (dst / "terraform.tfvars.json").write_text(json.dumps(variables, indent=2))
    return dst


def _tf(args: list[str], cwd: Path, timeout: int = 600) -> tuple[int, str]:
    binary = get_settings().terraform_bin
    if shutil.which(binary) is None:
        raise TerraformError(f"Terraform binary '{binary}' not found on the server PATH")
    env = {**os.environ, "TF_IN_AUTOMATION": "1", "TF_INPUT": "0"}
    p = subprocess.run([binary, *args], cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, (p.stdout + ("\n" + p.stderr if p.stderr else "")).strip()


def init_and_validate(run_id: int) -> tuple[bool, str]:
    d = run_dir(run_id)
    code, out = _tf(["init", "-backend=false", "-input=false", "-no-color"], d)
    if code != 0:
        return False, out
    code2, out2 = _tf(["validate", "-no-color"], d)
    return code2 == 0, out + "\n\n" + out2


def plan(run_id: int) -> tuple[bool, str, dict]:
    d = run_dir(run_id)
    code, out = _tf(["plan", "-input=false", "-no-color", "-lock=false", "-out=plan.tfplan"], d)
    if code != 0:
        return False, out, {}
    code2, js = _tf(["show", "-json", "plan.tfplan"], d)
    summary = summarize_plan(json.loads(js)) if code2 == 0 else {}
    summary["plan_sha256"] = file_sha(d / "plan.tfplan")
    return True, out, summary


def summarize_plan(plan_json: dict) -> dict:
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0, "no-op": 0}
    changes = []
    for rc in plan_json.get("resource_changes", []):
        actions = rc.get("change", {}).get("actions", [])
        key = "replace" if actions == ["delete", "create"] or actions == ["create", "delete"] else (actions[0] if actions else "no-op")
        key = "no-op" if key == "read" else key
        counts[key] = counts.get(key, 0) + 1
        if key != "no-op":
            changes.append({"address": rc.get("address"), "action": key, "type": rc.get("type")})
    return {"counts": counts, "changes": changes, "destructive": counts["delete"] + counts["replace"] > 0}


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def apply(run_id: int, expected_sha: str) -> tuple[bool, str]:
    if os.environ.get("TERRAFORM_APPLY_ENABLED", "false").lower() != "true":
        raise TerraformError("Apply is disabled on this server (set TERRAFORM_APPLY_ENABLED=true to allow approved applies)")
    d = run_dir(run_id)
    if file_sha(d / "plan.tfplan") != expected_sha:
        raise TerraformError("Saved plan changed since approval; re-plan and re-approve")
    code, out = _tf(["apply", "-input=false", "-no-color", "plan.tfplan"], d, timeout=3600)
    return code == 0, out
