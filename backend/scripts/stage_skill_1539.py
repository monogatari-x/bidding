"""D50 Phase C step 1: fork active root 1.5.38 -> candidate 1.5.39 (follow-up-service chapter card).

Only the new card chapters/10-followup.md and the manifest change.  The active root, every frozen
candidate and versions/ are left untouched; nothing is applied.
"""
from pathlib import Path
import shutil
import sys

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path("var/quality/s2-implementation-2026-10-29")
REVIEW = OUT / "d50-review"
PARENT_VERSION = "1.5.38"
PARENT_HASH = "8ae9fc11d9a04d4b2c272e92b4f22c08c7dda04375da8c325e7e6a966d6cff53"
VERSION = "1.5.39"
CARD_SRC = REVIEW / "10-followup.md"
CARD_REL = "chapters/10-followup.md"

DESCRIPTION_NOTES = (
    "D50 follow-up-service chapter card. Two changes. (1) New chapters/10-followup.md defines the "
    "post-submission service chapter: a fixed five-section skeleton (service scope and stage interface, "
    "organisation and attendance, response method and response time limits, change and review-comment "
    "handling, service records/archives/technical support), the three-element rule for every service "
    "item (service item, responsible post, response mechanism), an explicit consistency rule that "
    "reuses the personnel card's stage split (the design-submission deadline covers submission only; "
    "construction cooperation starts on the employer's notice and keeps personnel relatively fixed) "
    "without restating the named personnel table, and a rule that specific time limits, attendance "
    "numbers and visit frequencies are written only with a tender or contract basis, otherwise the "
    "mechanism alone. Cross-chapter division of work covers personnel, organisation, scheme, measures, "
    "difficulty, safety and suggestions. (2) The new followup entry is registered last in the chapter "
    "list with outline_policy: refine_only, so its sub-outline can refine but not append "
    "near-duplicates; keeping it last also leaves the positional scoring:N fallback unchanged. "
    "Keyword scores for every other chapter title are unchanged; the eleventh chapter previously "
    "routed to the personnel card (score 6 from 人员安排+人员) and now routes here (score 22). "
    "The ten existing chapter cards are byte-identical to 1.5.38."
)

DESCRIPTION = (
    "Candidate: new follow-up-service chapter card (five sections, service-item/post/response "
    "three-element rule, personnel-stage consistency, no invented limits, refine_only) on top of 1.5.38"
)


def main():
    assert not (OUT / f"candidate-{VERSION}").exists(), "refusing to overwrite a frozen candidate"
    active = skills.load_skill(root=Path("skills"))
    active_hash = skills.hash_file_index(skills.file_index(active))
    assert active_hash == PARENT_HASH, active_hash
    assert active["version"] == PARENT_VERSION
    assert len(active["chapters"]) == 10

    target = OUT / f"candidate-{VERSION}"
    shutil.copytree(
        Path("skills") / "water_design_v1",
        target / "water_design_v1",
        ignore=shutil.ignore_patterns("versions"),
    )
    package = target / "water_design_v1"
    assert not (package / "versions").exists()

    shutil.copyfile(CARD_SRC, package / CARD_REL)

    manifest_path = package / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text("utf-8"))
    manifest.update(
        version=VERSION,
        updated_at="2026-11-05",
        description=DESCRIPTION,
        description_notes=DESCRIPTION_NOTES,
    )
    assert [entry["key"] for entry in manifest["chapters"]][-1] == "suggestions"
    manifest["chapters"].append(
        {
            "key": "followup",
            "title": "后续服务人员安排",
            "file": CARD_REL,
            "keywords": ["后续服务人员安排", "后续服务人员", "后续服务", "服务人员安排"],
            "outline_policy": "refine_only",
        }
    )
    manifest_path.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    skill = skills.load_skill(root=target)
    assert skill["version"] == VERSION
    assert len(skill["chapters"]) == 11
    assert list(skill["chapters"])[-1] == "followup"
    guidance = skills.select_chapter_guidance("后续服务人员安排", skill=skill)
    assert guidance and guidance["key"] == "followup", guidance and guidance.get("key")
    assert guidance.get("outline_policy") == "refine_only"

    after = skills.hash_file_index(skills.file_index(skill))
    root_now = skills.hash_file_index(skills.file_index(skills.load_skill(root=Path("skills"))))
    assert root_now == PARENT_HASH, "active root must remain 1.5.38"
    print({
        "candidate_root": str(target),
        "version": skill["version"],
        "content_hash": after,
        "chapter_count": len(skill["chapters"]),
        "guidance_key": guidance["key"],
        "outline_policy": guidance.get("outline_policy"),
        "active_root_hash": root_now,
        "active_root_unchanged": root_now == PARENT_HASH,
    })


if __name__ == "__main__":
    main()
