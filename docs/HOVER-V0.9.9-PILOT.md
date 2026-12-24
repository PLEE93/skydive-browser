# Skydive for Aurelius — Hover v0.9.9 Pinned Reference & macOS Pilot Kit

## Pinned Upstream Revision
- **Repository:** `https://github.com/promptadvisers/hover` (MIT License, Mark Kashef)
- **Pinned tag:** `v0.9.9`
- **Full commit SHA:** `30b5563ec06b5acd84477d5ca072c0cee1d44af4` (2026-12-23T06:08:33Z)
- **Signed macOS DMG SHA-256:** `f222fb14e07b848d9652d330be98d8549b77ef527c2b41ed6e6710fc0ec6a740`
- **Later releases evaluated (`v0.9.10`–`v0.9.12`):** All released 2026-12-23 (`429c560025eb8907a9f5b0bdb57e7c569cfceb61`); changes are macOS desktop window-focus, Chrome wheel scrolling, and VS Code/TextEdit read-only handling. `v0.9.9` remains the pinned baseline for Aurelius's Decision-2 five-check & guard port.

## Docs vs. Demo Video (`https://www.youtube.com/watch?v=nuDQ-xR0nLY`)
- **Video title:** "This Lets You Run ChatGPT Skydive With ANY Model" (Mark Kashef, `@Mark_Kashef`)
- **Separate desktop app:** Hover is an independent MIT-licensed desktop app, NOT a way to swap models inside ChatGPT Skydive.
- **What the demo shows vs. v0.9.9 docs:**
  - *Every click double-checked:* Applies to desktop clicks/typing when Gemini Decision 2 (`gemini-decision-2`, Google AI Studio key) is enabled; local procedures skip it.
  - *~150 ms latency:* Measured 144 ms median (40 controls) and 387 ms median full verified click on one Toronto Mac (Dec 19, 2026); Aurelius measured 130–285 ms live from Hetzner.
  - *Platform scope:* **macOS 14+ is primary.** Windows is **experimental**. Linux desktop control is a **Hyprland preview** (`HOVER_HYPRLAND_CONTROL=1`).
- **Hetzner server rule:** Keep the Hetzner host strictly **backend-only** — never install desktop control there or expose Hover's bridge to the internet.

## Reproducible macOS 14+ Isolated Pilot Procedure
1. Create a fresh macOS 14+ OS test user with **no production keys or sessions**.
2. Install either the signed, notarized `Hover-macOS.dmg` (verify SHA-256 above) or build from pinned source at tag `v0.9.9` (`30b5563ec06b5acd84477d5ca072c0cee1d44af4`) with Node.js 24+, Rust 1.95+, and Xcode Command Line Tools:
   ```sh
   git clone --branch v0.9.9 https://github.com/promptadvisers/hover.git
   cd hover
   npm ci --ignore-scripts --no-audit --no-fund
   cargo run --manifest-path src-rust/Cargo.toml --bin reflexdesk -- doctor
   HOVER_DATA_DIR=/tmp/hover-try npm run dev
   ```
3. Start in **Safety mode**, **Text only**, **incognito shield ON**, **screen sharing OFF**.
4. Press **Option+Space** to open the floating command bar.
5. Grant only the permissions needed for the isolated fixture: **Accessibility** and **Input Monitoring** for desktop input, **Screen Recording** only if an image test is required, and **Microphone** only for the voice phase.
6. Prove the execution model switch first (two different execution models driving the same isolated fixture with Decision 2 traces recorded).
