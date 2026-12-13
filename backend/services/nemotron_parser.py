"""Optional Nemotron Parse adapter using an OpenAI-compatible vLLM endpoint."""
import base64
import os
import re
import fitz
import requests

TASK_PROMPT = "</s><s><predict_classes><output_markdown><predict_text_in_pic>"

def parse_pdf_with_nemotron(file_bytes, filename="document.pdf"):
    endpoint = os.getenv("NEMOTRON_API_URL", "").strip()
    if not endpoint:
        return None
    endpoint = endpoint.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions" if endpoint.endswith("/v1") else "/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    key = os.getenv("NEMOTRON_API_KEY", "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    pages, texts = [], []
    dpi = max(72, min(int(os.getenv("NEMOTRON_DPI", "150")), 200))
    limit = max(1, int(os.getenv("NEMOTRON_MAX_PAGES", "20")))
    with fitz.open(stream=file_bytes, filetype="pdf") as pdf:
        if len(pdf) > limit:
            raise ValueError(f"Nemotron page limit is {limit}; document has {len(pdf)} pages")
        for i, page in enumerate(pdf):
            pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
            image = base64.b64encode(pix.tobytes("png")).decode("ascii")
            body = {"model": os.getenv("NEMOTRON_MODEL", "nvidia/Nemotron-3.5-Parse"),
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": TASK_PROMPT},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image}}]}],
                    "temperature": 0, "max_tokens": 7000, "top_k": 1,
                    "repetition_penalty": 1.1, "skip_special_tokens": False}
            response = requests.post(endpoint, headers=headers, json=body,
                timeout=(15, int(os.getenv("NEMOTRON_TIMEOUT_SECONDS", "180"))))
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]
            if isinstance(text, list):
                text = "\n".join(x.get("text", "") for x in text if isinstance(x, dict))
            text = re.sub(r"</?s>|<pad>|<predict_[^>]+>|<output_markdown>", "", str(text)).strip()
            pages.append({"page_number": i + 1, "title": f"Page {i + 1}", "text": text, "parser": "nemotron"})
            texts.append(text)
    return {"success": True, "pages_count": len(pages), "pages": pages,
            "text": "\n\n".join(texts), "parser": "nemotron", "source_filename": filename}
