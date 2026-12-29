#!/usr/bin/env python3
"""Строгий сборщик каталога. Только стандартная библиотека Python 3.11+.

Никакие скрипты подключённых репозиториев не выполняются. При --fetch код
самого сборщика должен быть доверенным: он загружает только перечисленные
публичные GitHub-репозитории. Лимиты загрузки git на транспортном уровне
не реализованы; для MVP ограничено время и объём локального дерева.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit

SLUG = re.compile(r"[a-z][a-z0-9-]{0,47}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
PDF = re.compile(r"lecture-([0-9]{4})\.pdf\Z")
MAX_PDF = 100 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
MAX_TREE = 300 * 1024 * 1024


class CatalogError(ValueError):
    pass


def check(condition, message):
    if not condition:
        raise CatalogError(message)


def slug(value):
    check(isinstance(value, str) and SLUG.fullmatch(value), f"Некорректный ID: {value!r}")
    return value


def title(value):
    check(isinstance(value, str) and value.strip() and len(value) <= 80
          and all(ord(char) >= 32 for char in value), "Название: 1–80 символов одной строкой")
    return value


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        check(key not in result, f"Повтор JSON-ключа: {key}")
        result[key] = value
    return result


def read_json(path):
    check(path.is_file() and not path.is_symlink(), f"Нет обычного файла: {path}")
    check(path.stat().st_size <= MAX_JSON, f"JSON слишком большой: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError) as error:
        raise CatalogError(f"Некорректный JSON {path.name}: {error}") from error
    check(isinstance(value, dict) and type(value.get("schema_version")) is int
          and value["schema_version"] == 1, f"Нужен schema_version: 1 в {path}")
    return value


def validate_sources(entries):
    keys(entries, {"schema_version", "sources"})
    check(isinstance(entries["sources"], list) and len(entries["sources"]) <= 100, "Слишком много источников")
    seen = set()
    for source in entries["sources"]:
        check(isinstance(source, dict), "Источник должен быть объектом")
        keys(source, {"id", "repository", "branch", "enabled"}, {"revision"})
        source_id = slug(source["id"])
        check(source_id not in seen, "Повтор ID источника")
        seen.add(source_id)
        check(isinstance(source["repository"], str) and REPO.fullmatch(source["repository"])
              and all(part not in {".", ".."} for part in source["repository"].split('/')), "Нужен owner/repository")
        check(isinstance(source["branch"], str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}", source["branch"])
              and ".." not in source["branch"], "Некорректная ветка")
        check(type(source["enabled"]) is bool, "enabled должен быть true/false")
        if "revision" in source:
            check(isinstance(source["revision"], str) and SHA.fullmatch(source["revision"]), "Некорректный revision")
    return entries["sources"]


def assert_tree(root):
    check(root.is_dir() and not root.is_symlink(), f"Нет папки источника: {root}")
    total = 0
    count = 0
    # rglob не следует в символические папки; сами ссылки всё равно отклоняются.
    for item in root.rglob("*"):
        if ".git" in item.relative_to(root).parts:
            continue
        count += 1
        check(count <= 15000, "Слишком много файлов/папок")
        check(not item.is_symlink(), f"Символические ссылки запрещены: {item.name}")
        check(item.is_file() or item.is_dir(), "Специальные файлы запрещены")
        if item.is_file():
            total += item.stat().st_size
            check(total <= MAX_TREE, "Дерево источника больше 300 МиБ")


def keys(value, required, optional=()):
    check(set(required) <= set(value), f"Отсутствуют поля: {set(required) - set(value)}")
    check(not set(value) - set(required) - set(optional), f"Неизвестные поля: {set(value) - set(required) - set(optional)}")


def load_source(root, source, revision):
    assert_tree(root)
    for item in root.iterdir():
        check(item.name in {".git", "README.md", "LICENSE", "LICENSE.md", "source.json", "collections"},
              f"Лишний файл/папка в корне источника: {item.name}")
    manifest = read_json(root / "source.json")
    keys(manifest, {"schema_version", "id", "title"})
    check(slug(manifest["id"]) == source["id"], "ID источника не совпал с реестром")
    title(manifest["title"])
    directory = root / "collections"
    if not directory.exists():
        return []
    check(directory.is_dir(), "collections должна быть папкой")
    result = []
    for folder in sorted(directory.iterdir()):
        check(folder.is_dir(), "В collections допускаются только папки наборов")
        collection_id = slug(folder.name)
        for item in folder.iterdir():
            check(item.name in {"collection.json", "lectures"}, f"Лишний файл набора: {item.name}")
        meta = read_json(folder / "collection.json")
        keys(meta, {"schema_version", "id", "title"}, {"lecture_titles"})
        check(slug(meta["id"]) == collection_id, "ID набора не совпал с папкой")
        title(meta["title"])
        names = meta.get("lecture_titles", {})
        check(isinstance(names, dict), "lecture_titles должен быть словарём")
        for number, name in names.items():
            check(isinstance(number, str) and re.fullmatch(r"[1-9][0-9]{0,3}", number), "Некорректный номер темы")
            check(isinstance(name, str) and len(name) <= 200 and all(ord(char) >= 32 for char in name), "Некорректная тема")
        lectures = []
        files = folder / "lectures"
        if files.exists():
            check(files.is_dir(), "lectures должна быть папкой")
            for pdf in sorted(files.iterdir()):
                match = PDF.fullmatch(pdf.name)
                check(pdf.is_file() and match and int(match[1]) > 0, f"Нужно имя lecture-0001.pdf, получено {pdf.name}")
                size = pdf.stat().st_size
                check(1 <= size <= MAX_PDF, f"PDF больше 100 МиБ или пуст: {pdf.name}")
                digest = hashlib.sha256()
                with pdf.open("rb") as handle:
                    check(handle.read(5) == b"%PDF-", f"Файл не начинается с PDF-сигнатуры: {pdf.name}")
                    handle.seek(0)
                    while block := handle.read(65536):
                        digest.update(block)
                number = int(match[1])
                lectures.append({
                    "number": number, "title": names.get(str(number), ""), "size_bytes": size,
                    "sha256": digest.hexdigest(),
                    "url": f"https://raw.githubusercontent.com/{source['repository']}/{revision}/collections/{collection_id}/lectures/{pdf.name}",
                })
        check(set(names) <= {str(lecture["number"]) for lecture in lectures}, "Название задано для отсутствующей лекции")
        result.append({"source_id": source["id"], "id": collection_id, "title": meta["title"], "lectures": lectures})
    return result


def resolve_revision(root, source):
    if "revision" in source:
        revision = source["revision"]
    else:
        try:
            revision = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                                      capture_output=True, text=True, timeout=15).stdout.strip()
        except (OSError, subprocess.SubprocessError) as error:
            raise CatalogError("Для локального источника нужен git HEAD или revision в реестре") from error
    check(isinstance(revision, str) and SHA.fullmatch(revision), "Нужен полный commit SHA из 40 строчных hex-символов")
    return revision


def build(registry, sources_root, output, base_url):
    parsed = urlsplit(base_url)
    check(parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password
          and not parsed.query and not parsed.fragment and parsed.port in (None, 443), "base-url должен быть HTTPS-адресом каталога")
    assert_tree(registry)
    entries = read_json(registry / "sources.json")
    collections, revisions = [], {}
    for source in validate_sources(entries):
        source_id = source["id"]
        if not source["enabled"]:
            continue
        root = sources_root / source_id
        revision = resolve_revision(root, source)
        revisions[source_id] = revision
        collections.extend(load_source(root, source, revision))
    check(len(collections) <= 1000 and sum(len(c["lectures"]) for c in collections) <= 5000, "Каталог превысил ограничения")
    collection_keys = {(c["source_id"], c["id"]) for c in collections}
    directions = []
    directory = registry / "directions"
    check(directory.is_dir(), "Нет папки directions")
    for folder in sorted(directory.iterdir()):
        check(folder.is_dir(), "В directions разрешены только папки")
        direction = read_json(folder / "direction.json")
        keys(direction, {"schema_version", "id", "title", "order", "subjects"})
        check(slug(direction["id"]) == slug(folder.name), "ID направления не совпал с папкой")
        title(direction["title"])
        check(type(direction["order"]) is int, "order должен быть целым")
        check(isinstance(direction["subjects"], list) and len(direction["subjects"]) <= 40, "Не более 40 предметов")
        seen = set()
        for subject in direction["subjects"]:
            check(isinstance(subject, dict), "Предмет должен быть объектом")
            keys(subject, {"id", "title", "order", "source_id", "collection_id"}, {"category"})
            slug(subject["id"]); title(subject["title"])
            check(subject["id"] not in seen, "Повтор предмета внутри направления")
            seen.add(subject["id"])
            check(type(subject["order"]) is int, "order должен быть целым")
            slug(subject["source_id"]); slug(subject["collection_id"])
            check((subject["source_id"], subject["collection_id"]) in collection_keys, "Предмет ссылается на отсутствующий набор")
            if subject.get("category") is not None:
                title(subject["category"])
        direction.pop("schema_version")
        directions.append(direction)
    check(1 <= len(directions) <= 40, "Нужно от 1 до 40 направлений")
    core = {"schema_version": 1, "directions": sorted(directions, key=lambda d: (d["order"], d["id"])),
            "collections": collections}
    revision = hashlib.sha256(json.dumps({**core, "sources": revisions}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]
    catalog = {**core, "revision": revision, "generated_at": datetime.now(timezone.utc).isoformat()}
    payload = json.dumps(catalog, ensure_ascii=False, indent=2).encode()
    check(len(payload) <= MAX_JSON, "Каталог больше 2 МиБ")
    digest = hashlib.sha256(payload).hexdigest()
    filename = f"catalog.{digest}.json"
    pointer = {"schema_version": 1, "revision": revision, "catalog_url": base_url.rstrip('/') + '/' + filename, "sha256": digest}
    # Публикация начинается только после успешной проверки всего дерева.
    output.mkdir(parents=True, exist_ok=True)
    (output / filename).write_bytes(payload)
    temporary = output / "version.json.tmp"
    temporary.write_text(json.dumps(pointer, indent=2), encoding="utf-8")
    temporary.replace(output / "version.json")
    return catalog, pointer


def fetch_sources(registry, destination):
    entries = validate_sources(read_json(registry / "sources.json"))
    for source in entries:
        source_id = source["id"]
        if not source["enabled"]:
            continue
        repo = source["repository"]
        branch = source["branch"]
        # Не используем shell=True и не выполняем hooks/скрипты источников.
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "clone", "--depth", "1", "--single-branch",
                        f"--branch={branch}", f"https://github.com/{repo}.git", str(destination / source_id)],
                       check=True, timeout=180, env={**__import__('os').environ, "GIT_TERMINAL_PROMPT": "0"})
        actual = resolve_revision(destination / source_id, {})
        if "revision" in source:
            check(actual == source["revision"], "Ветка не соответствует закреплённому revision; обновите источник осознанно")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sources", type=Path, help="Папка с источниками, разложенными по source_id")
    group.add_argument("--fetch", action="store_true", help="Скачать разрешённые публичные GitHub-источники")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="lecture-sources-") as temporary:
            root = args.sources or Path(temporary)
            if args.fetch:
                fetch_sources(args.registry, root)
            catalog, _ = build(args.registry, root, args.output, args.base_url)
        print(f"OK: {len(catalog['directions'])} направлений, ревизия {catalog['revision']}")
    except (CatalogError, OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Ошибка каталога: {error}\n")


if __name__ == "__main__":
    main()
