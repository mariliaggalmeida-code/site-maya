#!/usr/bin/env python3
"""Render Maya's PDF collection and build the public JSON catalog."""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from bisect import bisect_left
from pathlib import Path
from typing import Any

import pymupdf


ROOT = Path(__file__).resolve().parents[1]
CATEGORY_NAMES = {
    "HISTORINHAS": "Historinhas",
    "PARLENDAS": "Parlendas",
    "QUADRINHAS": "Quadrinhas",
    "CANTIGAS": "Cantigas",
    "TRAVA LINGUAS": "Trava-línguas",
    "TRAVA-LINGUAS": "Trava-línguas",
}
CATEGORY_ICONS = {
    "HISTORINHAS": "📚",
    "PARLENDAS": "🗣️",
    "QUADRINHAS": "✨",
    "CANTIGAS": "🎶",
    "TRAVA LINGUAS": "👅",
    "TRAVA-LINGUAS": "👅",
}
PAGE_BASED_CATEGORIES = {
    "CANTIGAS",
    "PARLENDAS",
    "QUADRINHAS",
    "TRAVA LINGUAS",
    "TRAVA-LINGUAS",
}
SUPPLEMENTARY_PAGE_MARKERS = re.compile(
    r"dados internacionais de catalog|ficha catalog|isbn|creative commons|"
    r"dominio publico|leitura dialogada|narracao de historias|"
    r"atividades diversas|orientacoes|dicas para os pais|"
    r"creditos|todos os direitos reservados",
)
WORD_CHARACTER = r"[^\W\d_]"
WORD = rf"{WORD_CHARACTER}+"


def normalize_extracted_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(rf"({WORD})-\s+({WORD})", r"\1\2", value)
    value = re.sub(
        rf"({WORD_CHARACTER}*(?:fi|fl))\s+-\s+({WORD})",
        r"\1\2",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        rf"({WORD_CHARACTER}*(?:fi|fl))[ \t]+({WORD})",
        r"\1\2",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"\bpalvras\b", "palavras", value)
    return unicodedata.normalize("NFC", value)


def slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")
    return slug or "item"


def clean_lines(value: str) -> list[str]:
    lines = []
    for line in value.splitlines():
        line = normalize_extracted_text(re.sub(r"\s+", " ", line).strip())
        if line and not re.fullmatch(r"\d+", line):
            lines.append(line)
    return lines


def extract_page_text(page: pymupdf.Page, keep_line_breaks: bool) -> str:
    if keep_line_breaks:
        raw_text = page.get_text(
            "text",
            flags=pymupdf.TEXT_DEHYPHENATE,
            sort=True,
        )
        return normalize_extracted_text("\n".join(clean_lines(raw_text))).strip()

    paragraphs = []
    for block in page.get_text("blocks", flags=pymupdf.TEXT_DEHYPHENATE, sort=True):
        block_text = block[4]
        lines = clean_lines(block_text)
        if lines:
            paragraphs.append(" ".join(lines))
    return normalize_extracted_text("\n\n".join(paragraphs)).strip()


def extract_song_lyrics(page: pymupdf.Page) -> str:
    lines = []
    for block in page.get_text("dict", sort=True)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(
                span["text"] for span in line["spans"] if span["size"] >= 10
            )
            text = normalize_extracted_text(re.sub(r"\s+", " ", text).strip())
            if text and not re.fullmatch(r"\d+", text):
                lines.append((line["bbox"][1], line["bbox"][0], text))
    return normalize_extracted_text(
        "\n".join(line[2] for line in sorted(lines))
    ).strip()


def page_lines_with_positions(page: pymupdf.Page) -> list[tuple[str, float, float]]:
    lines = []
    for block in page.get_text("dict", sort=True)["blocks"]:
        for line in block.get("lines", []):
            text = normalize_extracted_text(
                "".join(span["text"] for span in line["spans"]).strip()
            )
            if text and not re.fullmatch(r"\d+", text):
                lines.append((text, line["bbox"][1], line["bbox"][3]))
    return sorted(lines, key=lambda line: (line[1], line[0]))


def story_heading(page: pymupdf.Page) -> str | None:
    lines = page_lines_with_positions(page)
    if len(lines) < 2:
        return None
    title, _, title_bottom = lines[0]
    _, following_top, _ = lines[1]
    if len(title) <= 80 and following_top - title_bottom >= 12:
        return title
    return None


def page_title(page: pymupdf.Page) -> str | None:
    candidates = []
    for block in page.get_text("dict", sort=True)["blocks"]:
        for line in block.get("lines", []):
            spans = [span for span in line["spans"] if span["size"] >= 9]
            text = normalize_extracted_text(
                re.sub(r"\s+", " ", "".join(span["text"] for span in spans)).strip()
            )
            if (
                text
                and not re.fullmatch(r"\d+", text)
                and not text.casefold().startswith("tom:")
            ):
                candidates.append((line["bbox"][1], line["bbox"][0], text))
    return min(candidates)[2] if candidates else None


def normalized_title(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).casefold()
    without_accents = "".join(
        character for character in normalized if not unicodedata.combining(character)
    )
    return re.sub(r"[^a-z0-9]+", "", without_accents)


def remove_repeated_title(text: str, title: str | None) -> str:
    if not title:
        return text
    title_key = normalized_title(title)
    if not title_key:
        return text
    lines = text.splitlines()
    while lines and normalized_title(lines[0]) == title_key:
        lines.pop(0)
    return "\n".join(lines).strip()


def illustration_clip(page: pymupdf.Page) -> pymupdf.Rect | None:
    text_boxes = []
    for block in page.get_text("dict", sort=True)["blocks"]:
        for line in block.get("lines", []):
            if not any(span["text"].strip() for span in line["spans"]):
                continue
            x0, y0, x1, y1 = line["bbox"]
            text_boxes.append(
                (
                    max(page.rect.x0, x0 - 3),
                    max(page.rect.y0, y0 - 3),
                    min(page.rect.x1, x1 + 3),
                    min(page.rect.y1, y1 + 3),
                )
            )
    if not text_boxes:
        return None

    x_edges = {page.rect.x0, page.rect.x1}
    y_edges = {page.rect.y0, page.rect.y1}
    for x0, y0, x1, y1 in text_boxes:
        x_edges.update((x0, x1))
        y_edges.update((y0, y1))
    x_coordinates = sorted(x_edges)
    y_coordinates = sorted(y_edges)
    column_count = len(x_coordinates) - 1
    row_count = len(y_coordinates) - 1
    coverage = [[0] * (column_count + 1) for _ in range(row_count + 1)]

    for x0, y0, x1, y1 in text_boxes:
        left = bisect_left(x_coordinates, x0)
        right = bisect_left(x_coordinates, x1)
        top = bisect_left(y_coordinates, y0)
        bottom = bisect_left(y_coordinates, y1)
        coverage[top][left] += 1
        coverage[bottom][left] -= 1
        coverage[top][right] -= 1
        coverage[bottom][right] += 1

    heights = [0.0] * column_count
    largest_area = 0.0
    largest_rectangle = None
    for row in range(row_count):
        row_height = y_coordinates[row + 1] - y_coordinates[row]
        for column in range(column_count):
            if row:
                coverage[row][column] += coverage[row - 1][column]
            if column:
                coverage[row][column] += coverage[row][column - 1]
            if row and column:
                coverage[row][column] -= coverage[row - 1][column - 1]
            if coverage[row][column] == 0:
                heights[column] += row_height
            else:
                heights[column] = 0.0

        stack = []
        for column in range(column_count + 1):
            height = heights[column] if column < column_count else 0.0
            start = column
            while stack and stack[-1][1] > height:
                left, rectangle_height = stack.pop()
                area = rectangle_height * (x_coordinates[column] - x_coordinates[left])
                if area > largest_area:
                    largest_area = area
                    largest_rectangle = pymupdf.Rect(
                        x_coordinates[left],
                        y_coordinates[row + 1] - rectangle_height,
                        x_coordinates[column],
                        y_coordinates[row + 1],
                    )
                start = left
            if height and (not stack or stack[-1][1] < height):
                stack.append((start, height))

    if largest_rectangle is None:
        raise ValueError("Não foi possível encontrar um recorte sem texto.")
    return largest_rectangle


def display_name(directory_name: str) -> str:
    return CATEGORY_NAMES.get(directory_name.upper(), directory_name.title())


def narrative_page_indexes(page_texts: list[str]) -> list[int]:
    indexes = []
    for index in range(2, len(page_texts)):
        normalized_text = unicodedata.normalize(
            "NFKD",
            page_texts[index],
        ).encode("ascii", "ignore").decode("ascii").casefold()
        normalized_text = re.sub(r"\s+", " ", normalized_text)
        if SUPPLEMENTARY_PAGE_MARKERS.search(normalized_text):
            break
        indexes.append(index)
    return indexes


def item_record(
    title: str,
    item_id: str,
    source_name: str,
    page_indexes: list[int],
    page_texts: list[str],
    page_titles: list[str | None],
    category_id: str,
    image_root: Path,
    document: pymupdf.Document,
) -> dict[str, Any]:
    pages = []
    for page_index in page_indexes:
        page_number = page_index + 1
        image_path = (
            image_root
            / category_id
            / item_id
            / f"pagina-{page_number:03d}.jpg"
        )
        image_path.parent.mkdir(parents=True, exist_ok=True)
        page_source = document[page_index]
        clip = illustration_clip(page_source)
        pixmap = page_source.get_pixmap(
            matrix=pymupdf.Matrix(1.6, 1.6),
            colorspace=pymupdf.csRGB,
            alpha=False,
            clip=clip,
        )
        image_path.write_bytes(pixmap.tobytes("jpg", jpg_quality=88))
        page: dict[str, Any] = {
            "number": page_number,
            "image": "/" + image_path.relative_to(image_root.parent.parent).as_posix(),
            "text": page_texts[page_index],
        }
        if page_titles[page_index]:
            page["title"] = page_titles[page_index]
        pages.append(page)
    return {
        "id": item_id,
        "title": title,
        "source": source_name,
        "pages": pages,
    }


def unique_id(title: str, used_ids: set[str], suffix: str) -> str:
    base = slugify(title)
    item_id = base
    if item_id in used_ids:
        item_id = f"{base}-{suffix}"
    used_ids.add(item_id)
    return item_id


def build_regular_item(
    pdf_path: Path,
    category_id: str,
    image_root: Path,
    used_ids: set[str],
) -> dict[str, Any]:
    with pymupdf.open(pdf_path) as document:
        page_texts = [extract_page_text(page, False) for page in document]
        page_indexes = narrative_page_indexes(page_texts)
        page_titles: list[str | None] = [None] * len(document)
        title_lines = clean_lines(document[0].get_text("text", sort=True))
        title = title_lines[0] if title_lines else pdf_path.stem.title()
        item_id = unique_id(title, used_ids, slugify(pdf_path.stem))
        return item_record(
            title,
            item_id,
            pdf_path.name,
            page_indexes,
            page_texts,
            page_titles,
            category_id,
            image_root,
            document,
        )


def build_page_items(
    pdf_path: Path,
    category_id: str,
    image_root: Path,
    used_ids: set[str],
) -> list[dict[str, Any]]:
    items = []
    with pymupdf.open(pdf_path) as document:
        if category_id == "cantigas":
            page_texts = [extract_song_lyrics(page) for page in document]
        else:
            page_texts = [extract_page_text(page, True) for page in document]
        page_titles = [page_title(page) for page in document]
        content_indexes = narrative_page_indexes(page_texts)
        if category_id == "parlendas":
            page_texts = [
                remove_repeated_title(text, title)
                for text, title in zip(page_texts, page_titles)
            ]

        for page_index in content_indexes:
            title = page_titles[page_index] or f"Página {page_index + 1}"
            item_id = unique_id(title, used_ids, f"pagina-{page_index + 1}")
            items.append(
                item_record(
                    title,
                    item_id,
                    pdf_path.name,
                    [page_index],
                    page_texts,
                    page_titles,
                    category_id,
                    image_root,
                    document,
                )
            )

    return items


def build_multistory_items(
    pdf_path: Path,
    category_id: str,
    image_root: Path,
    used_ids: set[str],
) -> list[dict[str, Any]]:
    items = []
    with pymupdf.open(pdf_path) as document:
        page_texts = [extract_page_text(page, False) for page in document]
        content_indexes = narrative_page_indexes(page_texts)
        headings = {
            index: story_heading(document[index])
            for index in content_indexes
        }
        starts = [index for index, heading in headings.items() if heading]
        if not starts or starts[0] != content_indexes[0]:
            starts.insert(0, content_indexes[0])

        for start_index, next_start in zip(
            starts,
            starts[1:] + [content_indexes[-1] + 1],
        ):
            title = headings.get(start_index)
            if not title:
                cover_lines = clean_lines(document[0].get_text("text", sort=True))
                title = cover_lines[0] if cover_lines else pdf_path.stem.title()
            item_id = unique_id(title, used_ids, f"pagina-{start_index + 1}")
            items.append(
                item_record(
                    title,
                    item_id,
                    pdf_path.name,
                    list(range(start_index, next_start)),
                    page_texts,
                    [None] * len(document),
                    category_id,
                    image_root,
                    document,
                )
            )

    return items


def remove_unreferenced_images(image_root: Path, catalog: dict[str, Any]) -> None:
    referenced = {
        (image_root.parent.parent / page["image"].lstrip("/")).resolve()
        for category in catalog["categories"]
        for item in category["items"]
        for page in item["pages"]
    }
    if not image_root.exists():
        return
    for image_path in image_root.rglob("*.jpg"):
        if image_path.resolve() not in referenced:
            image_path.unlink()
    for directory in sorted(image_root.rglob("*"), reverse=True):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()


def find_source_root(explicit_source: Path | None) -> Path:
    if explicit_source:
        source = explicit_source.resolve()
    else:
        candidates = [ROOT / "MAYA" / "HISTORINHAS", ROOT / "historinhas"]
        source = next((path for path in candidates if path.is_dir()), candidates[0])
    if not source.is_dir():
        raise FileNotFoundError(f"Pasta de PDFs não encontrada: {source}")
    return source


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        help="Pasta com uma subpasta por categoria (padrão: MAYA/HISTORINHAS ou historinhas)",
    )
    parser.add_argument(
        "--frontend",
        type=Path,
        default=ROOT / "frontend",
        help="Pasta pública da interface (padrão: frontend)",
    )
    args = parser.parse_args()
    source_root = find_source_root(args.source)
    frontend_root = args.frontend.resolve()
    image_root = frontend_root / "imagens" / "maya"

    categories = []
    pdf_count = 0
    page_count = 0
    for category_dir in sorted(path for path in source_root.iterdir() if path.is_dir()):
        category_name = category_dir.name
        category_id = slugify(category_name)
        used_ids: set[str] = set()
        items = []
        for pdf_path in sorted(category_dir.rglob("*.pdf")):
            pdf_count += 1
            if category_name.upper() in PAGE_BASED_CATEGORIES:
                items.extend(
                    build_page_items(pdf_path, category_id, image_root, used_ids)
                )
            elif (
                category_name.upper() == "HISTORINHAS"
                and "OUTRAS HISTORIAS" in slugify(pdf_path.stem).upper().replace("-", " ")
            ):
                items.extend(
                    build_multistory_items(
                        pdf_path,
                        category_id,
                        image_root,
                        used_ids,
                    )
                )
            else:
                items.append(
                    build_regular_item(
                        pdf_path,
                        category_id,
                        image_root,
                        used_ids,
                    )
                )
        page_count += sum(len(item["pages"]) for item in items)
        categories.append(
            {
                "id": category_id,
                "name": display_name(category_name),
                "icon": CATEGORY_ICONS.get(category_name.upper(), "📖"),
                "items": items,
            }
        )

    catalog = {"version": 1, "categories": categories}
    remove_unreferenced_images(image_root, catalog)
    catalog_path = frontend_root / "acervo-maya.json"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = catalog_path.with_suffix(".json.tmp")
    temporary_path.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(catalog_path)
    print(
        f"Acervo gerado: {catalog_path}\n"
        f"{len(categories)} categorias, {pdf_count} PDFs, "
        f"{page_count} páginas catalogadas."
    )


if __name__ == "__main__":
    main()
