import re
from pathlib import Path

from envutil import app_base

BASE = app_base(__file__)
SKILLS_DIR = BASE / "skills"


def _parse_bool(raw: str, default: bool = True) -> bool:
    val = raw.strip().lower()
    if val in ("true", "1", "yes", "ya", "on"):
        return True
    if val in ("false", "0", "no", "tidak", "off"):
        return False
    return default


def parse_skill_markdown(text: str, fallback_name: str) -> dict:
    """Parse optional --- frontmatter --- and markdown body from a skill file."""
    meta = {
        "name": fallback_name,
        "enabled": True,
        "triggers": [],
        "always_on": False,
        "accounts": [],
        "body": text.strip(),
    }
    stripped = text.lstrip("\ufeff")
    if not stripped.startswith("---"):
        return meta

    lines = stripped.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return meta

    for line in lines[1:end_idx]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "name" and value:
            meta["name"] = value
        elif key == "enabled":
            meta["enabled"] = _parse_bool(value, True)
        elif key == "always_on":
            meta["always_on"] = _parse_bool(value, False)
        elif key == "triggers":
            meta["triggers"] = [t.strip() for t in value.split(",") if t.strip()]
        elif key == "accounts":
            meta["accounts"] = [a.strip() for a in value.split(",") if a.strip()]

    meta["body"] = "\n".join(lines[end_idx + 1 :]).strip()
    return meta


def load_skills(skills_dir: Path | None = None) -> list[dict]:
    target = skills_dir or SKILLS_DIR
    if not target.exists():
        return []
    items: list[dict] = []
    for path in sorted(target.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        skill = parse_skill_markdown(raw, path.stem)
        skill["path"] = str(path)
        skill["slug"] = path.stem
        items.append(skill)
    return items


def skill_applies_to(skill: dict, account_session: str | None = None) -> bool:
    """Return True if the skill applies to all accounts or to the given account_session."""
    allowed = [a.strip() for a in (skill.get("accounts") or []) if a.strip()]
    if not account_session or not allowed:
        return True
    return account_session in allowed


def pick_skills(
    text: str,
    skills_dir: Path | None = None,
    account_session: str | None = None,
) -> list[dict]:
    """Return enabled skills that apply to account_session and match text (or always_on)."""
    matched: list[dict] = []
    for skill in load_skills(skills_dir):
        if not skill.get("enabled", True) or not skill.get("body"):
            continue
        if not skill_applies_to(skill, account_session):
            continue
        if skill.get("always_on"):
            matched.append(skill)
            continue
        for trigger in skill.get("triggers") or []:
            if re.search(rf"(?<!\w){re.escape(trigger)}(?!\w)", text, re.IGNORECASE):
                matched.append(skill)
                break
    return matched


def slugify_name(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower()).strip("-_")
    return slug or "skill-baru"


def save_skill(
    slug: str,
    name: str,
    enabled: bool,
    triggers: list[str],
    always_on: bool,
    body: str,
    skills_dir: Path | None = None,
    accounts: list[str] | None = None,
) -> Path:
    """Write a skill markdown file with frontmatter into skills_dir."""
    target = skills_dir or SKILLS_DIR
    target.mkdir(parents=True, exist_ok=True)
    clean_slug = slugify_name(slug or name)
    path = target / f"{clean_slug}.md"
    triggers_line = ", ".join(t.strip() for t in triggers if t.strip())
    accounts_list = [a.strip() for a in (accounts or []) if a.strip()]
    accounts_line = f"accounts: {', '.join(accounts_list)}\n" if accounts_list else ""
    content = (
        "---\n"
        f"name: {name.strip() or clean_slug}\n"
        f"enabled: {'true' if enabled else 'false'}\n"
        f"triggers: {triggers_line}\n"
        f"always_on: {'true' if always_on else 'false'}\n"
        f"{accounts_line}"
        "---\n"
        f"{body.strip()}\n"
    )
    path.write_text(content, encoding="utf-8")
    return path


def delete_skill(path: str | Path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
