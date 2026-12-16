#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

API_VERSION = "2024-07-01"
SEMANTIC_CONFIGURATION = "specialist-mesh-semantic"


def parse_frontmatter(path: Path) -> tuple[dict[str, str], str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"{path} must start with YAML frontmatter.")
    _, raw_metadata, body = text.split("---\n", 2)
    metadata: dict[str, str] = {}
    for line in raw_metadata.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition(":")
        if not separator:
            raise ValueError(f"Invalid frontmatter line in {path}: {line!r}")
        metadata[key.strip()] = value.strip()
    return metadata, body.strip()


def build_document(path: Path, source_base_url: str) -> dict[str, object]:
    metadata, content = parse_frontmatter(path)
    required = {
        "title",
        "domain",
        "locale",
        "doc_type",
        "version",
        "classification",
        "source_path",
    }
    missing = sorted(required - metadata.keys())
    if missing:
        raise ValueError(f"{path} is missing frontmatter fields: {', '.join(missing)}")

    relative_path = path.as_posix()
    source_path = metadata["source_path"].lstrip("/")
    source_url = metadata.get(
        "source_url",
        f"{source_base_url.rstrip('/')}/{source_path}",
    )
    tags = [tag.strip() for tag in metadata.get("tags", "").split(",") if tag.strip()]
    return {
        "@search.action": "mergeOrUpload",
        "id": hashlib.sha256(relative_path.encode("utf-8")).hexdigest(),
        "title": metadata["title"],
        "content": content,
        "domain": metadata["domain"],
        "locale": metadata["locale"],
        "doc_type": metadata["doc_type"],
        "version": metadata["version"],
        "classification": metadata["classification"],
        "authoritative": metadata.get("authoritative", "false").lower() == "true",
        "url": source_url,
        "tags": tags,
    }


def index_definition(index_name: str) -> dict[str, object]:
    return {
        "name": index_name,
        "fields": [
            {
                "name": "id",
                "type": "Edm.String",
                "key": True,
                "filterable": True,
                "retrievable": True,
            },
            {
                "name": "title",
                "type": "Edm.String",
                "searchable": True,
                "retrievable": True,
            },
            {
                "name": "content",
                "type": "Edm.String",
                "searchable": True,
                "retrievable": True,
            },
            {
                "name": "domain",
                "type": "Edm.String",
                "filterable": True,
                "facetable": True,
                "retrievable": True,
            },
            {
                "name": "locale",
                "type": "Edm.String",
                "filterable": True,
                "facetable": True,
                "retrievable": True,
            },
            {
                "name": "doc_type",
                "type": "Edm.String",
                "filterable": True,
                "facetable": True,
                "retrievable": True,
            },
            {
                "name": "version",
                "type": "Edm.String",
                "filterable": True,
                "retrievable": True,
            },
            {
                "name": "classification",
                "type": "Edm.String",
                "filterable": True,
                "retrievable": True,
            },
            {
                "name": "authoritative",
                "type": "Edm.Boolean",
                "filterable": True,
                "retrievable": True,
            },
            {
                "name": "url",
                "type": "Edm.String",
                "retrievable": True,
            },
            {
                "name": "tags",
                "type": "Collection(Edm.String)",
                "filterable": True,
                "facetable": True,
                "searchable": True,
                "retrievable": True,
            },
        ],
        "semantic": {
            "configurations": [
                {
                    "name": SEMANTIC_CONFIGURATION,
                    "prioritizedFields": {
                        "titleField": {"fieldName": "title"},
                        "prioritizedContentFields": [{"fieldName": "content"}],
                        "prioritizedKeywordsFields": [{"fieldName": "tags"}],
                    },
                }
            ]
        },
    }


def request_json(
    method: str,
    url: str,
    *,
    api_key: str,
    payload: dict[str, object] | None = None,
) -> dict[str, object]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=body,
        method=method,
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=60) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Azure AI Search returned {exc.code}: {details}") from exc
    except URLError as exc:
        raise RuntimeError(f"Could not reach Azure AI Search: {exc.reason}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create/update the Specialist Mesh Azure AI Search index."
    )
    parser.add_argument(
        "--documents",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "knowledge",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    endpoint = os.environ.get("AZURE_SEARCH_ENDPOINT", "").rstrip("/")
    index_name = os.environ.get("AZURE_SEARCH_INDEX_NAME", "specialist-mesh-kb")
    api_key = os.environ.get("AZURE_SEARCH_ADMIN_KEY", "")
    source_base_url = os.environ.get(
        "KNOWLEDGE_SOURCE_BASE_URL",
        "https://github.com/dsanchor/specialist-mesh/blob/main",
    )

    if not endpoint or not api_key:
        print(
            "AZURE_SEARCH_ENDPOINT and AZURE_SEARCH_ADMIN_KEY are required.",
            file=sys.stderr,
        )
        return 2

    documents = [
        build_document(path, source_base_url) for path in sorted(args.documents.glob("*.md"))
    ]
    if not documents:
        raise RuntimeError(f"No Markdown documents found in {args.documents}.")

    encoded_index = quote(index_name, safe="")
    definition_url = f"{endpoint}/indexes/{encoded_index}?api-version={API_VERSION}"
    upload_url = f"{endpoint}/indexes/{encoded_index}/docs/index?api-version={API_VERSION}"

    if args.dry_run:
        print(
            json.dumps(
                {
                    "index": index_definition(index_name),
                    "document_count": len(documents),
                    "documents": [
                        {
                            "id": document["id"],
                            "title": document["title"],
                            "domain": document["domain"],
                        }
                        for document in documents
                    ],
                },
                indent=2,
            )
        )
        return 0

    request_json(
        "PUT",
        definition_url,
        api_key=api_key,
        payload=index_definition(index_name),
    )
    result = request_json(
        "POST",
        upload_url,
        api_key=api_key,
        payload={"value": documents},
    )
    failed = failed_indexing_results(result)
    if failed:
        raise RuntimeError(f"Azure AI Search failed to index documents: {failed}")

    print(f"Indexed {len(documents)} Markdown documents into {index_name} at {endpoint}.")
    return 0


def failed_indexing_results(result: dict[str, object]) -> list[dict[str, object]]:
    failed = []
    for item in result.get("value", []):
        if item.get("succeeded", item.get("status", False)):
            continue
        failed.append(item)
    return failed


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError) as exc:
        print(f"Ingestion failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
