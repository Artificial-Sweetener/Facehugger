"""Hugging Face metadata normalization tests."""

from types import SimpleNamespace
from typing import cast

import httpx
import pytest
from huggingface_hub import HfApi
from huggingface_hub.errors import RepositoryNotFoundError
from pytest import MonkeyPatch

from facehugger.errors import MetadataError, RepositoryUnavailableError
from facehugger.indexer.metadata_sources import ModelInfoMetadataSource


class FakeApi:
    """Minimal model-info source with captured public response fields."""

    def __init__(self, sibling: object, gated: str | bool = False) -> None:
        self.sibling = sibling
        self.gated = gated

    def model_info(self, *_: object, **__: object) -> object:
        return SimpleNamespace(sha="1" * 40, siblings=[self.sibling], gated=self.gated)


def test_model_info_normalizes_only_lfs_sha256() -> None:
    """Git and Xet storage identifiers never become artifact SHA-256 values."""
    sibling = SimpleNamespace(
        rfilename="model.safetensors",
        size=42,
        blob_id="git-blob-id",
        lfs=SimpleNamespace(sha256="ab" * 32),
    )
    source = ModelInfoMetadataSource(cast(HfApi, FakeApi(sibling)))
    inspected, _ = source.inspect_repo("owner/model", None)
    file = inspected.files[0]
    assert file.content_sha256 == bytes.fromhex("ab" * 32)
    assert file.git_blob_oid == "git-blob-id"
    assert file.xet_hash is None
    assert file.storage == "lfs"


def test_model_info_preserves_the_public_gate_state() -> None:
    """Public gated metadata survives normalization for the lookup contract."""
    sibling = SimpleNamespace(rfilename="model.safetensors", size=42, blob_id=None, lfs=None)
    source = ModelInfoMetadataSource(cast(HfApi, FakeApi(sibling, gated="auto")))
    inspected, _ = source.inspect_repo("owner/model", None)
    assert inspected.gated is True


def test_model_info_reads_cataloged_legacy_id_rejected_by_sdk(monkeypatch: MonkeyPatch) -> None:
    """A cataloged legacy namespace uses the same public metadata endpoint and hash contract."""
    revision = "1" * 40

    def serve_metadata(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "huggingface.co"
        assert request.url.path == f"/api/models/-1/model/revision/{revision}"
        assert request.url.params["blobs"] == "true"
        return httpx.Response(
            200,
            json={
                "id": "-1/model",
                "sha": revision,
                "gated": "auto",
                "siblings": [
                    {
                        "rfilename": "model.safetensors",
                        "size": 42,
                        "lfs": {"sha256": "ab" * 32, "size": 42, "pointerSize": 120},
                    },
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(serve_metadata)) as client:
        monkeypatch.setattr(
            "facehugger.indexer.metadata_sources.get_session", lambda: client, raising=False
        )
        source = ModelInfoMetadataSource(HfApi(endpoint="https://huggingface.co", token=False))
        inspected, _ = source.inspect_repo("-1/model", revision)
        assert inspected.revision == revision
        assert inspected.gated is True
        assert inspected.files[0].content_sha256 == bytes.fromhex("ab" * 32)
        with pytest.raises(MetadataError):
            source.inspect_repo("../model", revision)


def test_model_info_rejects_invalid_lfs_sha256() -> None:
    """Malformed LFS metadata cannot enter the exact reverse index."""
    sibling = SimpleNamespace(
        rfilename="model.safetensors",
        size=42,
        blob_id="git-blob-id",
        lfs=SimpleNamespace(sha256="not-a-digest"),
    )
    source = ModelInfoMetadataSource(cast(HfApi, FakeApi(sibling)))
    with pytest.raises(MetadataError):
        source.inspect_repo("owner/model", None)


def test_model_info_marks_a_confirmed_missing_repository_as_unavailable() -> None:
    """A Hub repository 404 is distinct from a transient metadata failure."""

    class MissingRepositoryApi:
        """Model-info transport that reports one confirmed missing repository."""

        def model_info(self, *_: object, **__: object) -> object:
            response = httpx.Response(
                404,
                request=httpx.Request("GET", "https://huggingface.co/api/models/x"),
            )
            raise RepositoryNotFoundError("missing", response=response)

    source = ModelInfoMetadataSource(cast(HfApi, MissingRepositoryApi()))
    with pytest.raises(RepositoryUnavailableError):
        source.inspect_repo("owner/model", None)
