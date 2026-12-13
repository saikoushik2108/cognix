# Nemotron parser and synthetic case

The API keeps PyMuPDF for native-text PDFs. Set `NEMOTRON_PARSE_MODE=fallback` to call Nemotron when a PDF has little extractable text, or `always` to force page-image parsing. Configure an OpenAI-compatible vLLM endpoint in `backend/.env`; weights are not downloaded by the app. On a GPU/Linux host, run `vllm serve nvidia/Nemotron-3.5-Parse --host 127.0.0.1 --port 8001`, then set `NEMOTRON_API_URL=http://127.0.0.1:8001/v1/chat/completions`.

Generate the fictional linked procurement sample with `python backend/scripts/generate_synthetic_case.py`. Upload the agreement, PO, three invoices, and email thread from the Documents page. The invoice documents are also loaded into the structured invoice retrieval layer; all uploads produce entities, facts, relationships, and evidence as usual.

Suggested cross-document questions: “Does invoice 78100002 match the agreement price?”, “What did the email say about the credit note?”, “Which PO connects these invoices?”, and “What laptop unit price does agreement AGR-SYN-2026-041 specify?”\n\nAdditional questions: “What laptop unit price does agreement AGR-SYN-2026-041 specify?”, “What did the vendor promise about credit note CN-SYN-3001?”, and “Tell me about invoice 78100002.” All names and data are fictional; invoice 78100002 intentionally overbills two laptops by USD 100 before tax.
