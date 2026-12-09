from PIL import Image


def pdf_to_image(pdf: bytes, max_w: int, max_h: int) -> Image.Image:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    try:
        page = doc[0]
        w, h = page.get_size()
        scale = max(0.1, min(max_w / w, max_h / h))
        img = page.render(scale=scale).to_pil().convert("RGB")
        page.close()
    finally:
        doc.close()
    return img
