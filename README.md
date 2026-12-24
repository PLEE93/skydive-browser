# Skydive Browser Ecosystem

Open-source **Skydive-style browser control** powered by a **switchable execution model** (default: `glm-5.3-flash`) and **Google Gemini Decision 2** five-check pre-click verification (~150–280 ms, zero output tokens), adapted from Mark Kashef's MIT-licensed [Hover](https://github.com/promptadvisers/hover) (`v0.9.9`, commit `30b5563`).

## What's Inside
1. **Skydive Core Engine (`skydive/`)**
   - **Switchable execution model**: defaults to `glm-5.3-flash`, switchable at runtime to `glm-5.4`, `gpt-4o`, Gemini, OpenRouter, or any local/hosted OpenAI-compatible endpoint. Includes live `verify_model_switch()` proof recording served model IDs.
   - **Gemini Decision 2 Five-Check Verifier (`skydive/decision.py`)**: calls `v1beta/decisions` (`gemini-decision-2`) with Hover's exact five checks (`target_action`, `is_destructive_or_external`, `prompt_injection_detected`, `prev_step_succeeded`, `action_confidence_rubric`). Fail-closed on Google safety refusals.
   - **Deterministic Pre-Click Guard (`skydive/guard.py`)**: exact Hover v0.9.9 thresholds (injection `>= 0.45` block, prev-step `< 0.50` block, confidence `< 0.70` or clarity `< 1.35` escalate, destructive `>= 0.35` safety review, password & local injection protection).
2. **Dual Persistent Drivers (`skydive/drivers.py`)**
   - `server`: persistent Playwright Chromium session (cookies/DOM/localStorage stay intact across multi-step auth & token flows).
   - `chrome`: drives your own live Chrome tab through the included unpacked Chrome extension.
3. **MCP Server (`skydive mcp`)**
   - Drop-in stdio MCP server (`skydive_observe`, `skydive_run`, `skydive_verify_model_switch`) for Claude Desktop, Cursor, Codex, or any MCP client.
4. **Chrome Extension + Trigger-Word Voice Side Panel (`chrome-extension/`)**
   - Load-unpacked Manifest V3 extension with a **SKYDIVE ON/OFF** toggle, model selector, live Decision-2 trace viewer, and trigger-word voice dictation (no realtime TTS/STT required).
5. **Pinned Hover v0.9.9 Reference & macOS Pilot Kit (`docs/HOVER-V0.9.9-PILOT.md`)**

## Quickstart (2 Minutes)
```bash
git clone https://github.com/PLEE93/skydive-browser.git
cd skydive-browser
cp .env.example .env
# Add GOOGLE_API_KEY (for Decision 2) and ZAI_API_KEY / OPENAI_API_KEY / OPENROUTER_API_KEY

pip install -e ".[mcp,dev]"
playwright install chromium
pytest -v
```

### Run a Verified Browser Task
```bash
skydive run "Open Documentation and extract the API endpoint" --url https://example.com --model glm-5.3-flash
```

### Prove Model Switching (Live)
```bash
skydive switch-test "Open the Learn more link" --url https://example.com --model-a glm-5.3-flash --model-b glm-5.4
```

### Drive Your Own Chrome Browser (Extension + Side Panel)
1. Start the local bridge (localhost-only, `127.0.0.1:8765`):
   ```bash
   skydive server
   ```
2. Open `chrome://extensions` -> enable **Developer mode** -> **Load unpacked** -> select `chrome-extension/`.
3. Click the **Skydive** extension icon to open the side panel, toggle **SKYDIVE ON**, and type or dictate your task!

## License
MIT License. See [LICENSE](LICENSE).
