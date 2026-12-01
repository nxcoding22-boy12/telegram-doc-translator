import html
import io
from docx import Document
from ebooklib import epub
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def build_single_file(text: str, fmt: str, base_name: str, part_index: int | None = None) -> tuple[str, bytes]:
    suffix = f"_part{part_index}" if part_index is not None else ""
    stem = f"{base_name}{suffix}"
    fmt = fmt.upper()

    if fmt == "HTML":
        paragraphs = "".join(f"<p>{html.escape(line)}</p>" for line in text.splitlines() if line.strip())
        content = f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(stem)}</title></head><body>{paragraphs}</body></html>"
        return f"{stem}.html", content.encode("utf-8")

    if fmt == "DOCX":
        doc = Document()
        for line in text.splitlines():
            if line.strip():
                doc.add_paragraph(line)
        buf = io.BytesIO()
        doc.save(buf)
        return f"{stem}.docx", buf.getvalue()

    if fmt == "EPUB":
        book = epub.EpubBook()
        book.set_identifier(stem)
        book.set_title(stem)
        book.set_language("hi")

        body_html = "".join(f"<p>{html.escape(line)}</p>" for line in text.splitlines() if line.strip())
        chapter = epub.EpubHtml(title=stem, file_name="chapter_1.xhtml", lang="hi")
        chapter.content = f"<html><body><h1>{html.escape(stem)}</h1>{body_html}</body></html>"
        book.add_item(chapter)
        book.toc = (epub.Link("chapter_1.xhtml", stem, "chap1"),)
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = ["nav", chapter]

        buf = io.BytesIO()
        epub.write_epub(buf, book)
        return f"{stem}.epub", buf.getvalue()

    if fmt == "PDF":
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        width, height = letter
        y = height - 50
        for line in text.splitlines():
            for chunk in [line[i : i + 90] for i in range(0, max(len(line), 1), 90)]:
                if y < 50:
                    c.showPage()
                    y = height - 50
                c.drawString(50, y, chunk)
                y -= 15
        c.save()
        return f"{stem}.pdf", buf.getvalue()

    # Default: TXT
    return f"{stem}.txt", text.encode("utf-8")


def build_output_files(text: str, fmt: str, file_name: str, split_mb: str = "0") -> list[tuple[str, bytes]]:
    base_name = file_name.rsplit(".", 1)[0] if "." in file_name else file_name
    max_bytes = int(split_mb) * 1024 * 1024 if str(split_mb).isdigit() and int(split_mb) > 0 else 0

    if max_bytes <= 0:
        name, data = build_single_file(text, fmt, base_name)
        return [(name, data)]

    # Approximate text chunking by byte budget, then render each chunk in target format
    lines = text.splitlines(keepends=True)
    chunks: list[str] = []
    current: list[str] = []
    current_bytes = 0

    for line in lines:
        b = len(line.encode("utf-8"))
        if current and current_bytes + b > max_bytes:
            chunks.append("".join(current))
            current = [line]
            current_bytes = b
        else:
            current.append(line)
            current_bytes += b

    if current:
        chunks.append("".join(current))

    outputs: list[tuple[str, bytes]] = []
    for idx, chunk_text in enumerate(chunks, start=1):
        name, data = build_single_file(chunk_text, fmt, base_name, part_index=idx)
        outputs.append((name, data))
    return outputs
  
