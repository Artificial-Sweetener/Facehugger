"""GitHub Actions workflow contract tests."""

from pathlib import Path


def test_badge_publication_cannot_block_the_crawl() -> None:
    """Failures writing the README badges do not stop required crawl steps."""
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "crawl.yml"
    ).read_text(encoding="utf-8")
    optional_steps = [step for step in workflow.split("\n      - ") if "continue-on-error:" in step]
    assert len(optional_steps) == 2
    assert all("continue-on-error: true" in step for step in optional_steps)
    assert all("uses: ./.github/actions/publish-crawl-badges" in step for step in optional_steps)


def test_crawl_pipeline_propagates_failures_before_reading_outputs() -> None:
    """A failing crawler cannot be masked by tee or yield empty success outputs."""
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "crawl.yml"
    ).read_text(encoding="utf-8")
    step = workflow.split("      - id: crawl\n", 1)[1].split("      - name:", 1)[0]
    assert "shell: bash" in step
    assert step.index("set -euo pipefail") < step.index("uv run facehugger crawl")
    assert "jq --exit-status" in step


def test_full_crawl_restores_verified_immutable_checkpoints() -> None:
    """A corrupt mutable state release cannot discard more than one retained crawl batch."""
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "crawl.yml"
    ).read_text(encoding="utf-8")

    assert "retry_github()" in workflow
    assert "maximum_attempts=5" in workflow
    assert "restore_state()" in workflow
    assert 'retry_github restore_state "$checkpoint_tag"' in workflow
    assert "checkpoint_seen=false" in workflow
    assert "full-crawl-checkpoint-" in workflow
    assert "checkpoint_is_verified()" in workflow
    assert "PRAGMA integrity_check;" in workflow
    assert 'gh release create "$CHECKPOINT_TAG" --prerelease' in workflow
    assert "tail --lines=+9" in workflow
    assert "id: package_state" in workflow
    assert "zstd --quiet --test .facehugger/full.sqlite.zst" in workflow
    assert "steps.checkpoint.outputs.published == 'true'" in workflow
    assert 'retry_github gh release upload full-crawl-state "${assets[@]}" --clobber' in workflow


def test_full_crawl_chunks_state_and_reserves_publication_time() -> None:
    """The workflow keeps state recoverable within runner and release asset limits."""
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "crawl.yml"
    ).read_text(encoding="utf-8")

    assert "maximum_minutes=240" in workflow
    assert "split --bytes=1600000000" in workflow
    assert "full.sqlite.zst.parts.json" in workflow
    assert '"${assets[@]}"' in workflow
    assert "full.sqlite.zst.part-*" in workflow
    assert "steps.crawl_budget.outputs.minutes" in workflow


def test_checkpoint_verification_retries_before_publication_is_confirmed() -> None:
    """A dropped download is retried without masking archive validation failures."""
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "crawl.yml"
    ).read_text(encoding="utf-8")
    step = workflow.split("      - id: checkpoint\n", 1)[1].split("      - name:", 1)[0]
    assert "shell: bash" in step
    assert step.index("retry_github create_checkpoint") < step.index(
        "retry_github checkpoint_is_verified"
    )
    assert step.index("retry_github checkpoint_is_verified") < step.index('echo "published=true"')
    verification = step.split("checkpoint_is_verified() {", 1)[1]
    verification = verification.split("create_checkpoint() {", 1)[0]
    zstd_checks = [line for line in verification.splitlines() if "zstd --quiet --" in line]
    assert len(zstd_checks) == 2
    assert all(line.endswith("|| return 1") for line in zstd_checks)
