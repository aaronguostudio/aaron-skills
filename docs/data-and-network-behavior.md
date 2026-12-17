# Data and network behavior

The Demo bundle operates locally. Installation downloads dependencies and browser binaries. Recording contacts only the adapter's configured hosts during guarded capture. An interactive sign-in window is not host-locked; the user performs sign-in. Requested cloud narration sends supplied text to the selected ElevenLabs/Google account or configured company speech endpoint. Local voice discovery performs no downloads. Choosing local setup downloads Python packages from PyPI and model files from GitHub (Kokoro) or Hugging Face (Qwen). If needed, uv downloads a private Python build from GitHub. The model files are checked against pinned SHA-256 values. Local synthesis runs without sending script text to a speech service. Keys entered in the voice wizard stay in a separate private user-level credential file; they are not bundled, logged or put in render manifests. No service is selected as an automatic fallback.

Sessions use private local directories and files outside Git. POSIX uses owner-only modes; Windows removes inherited/other-user DACL entries and grants the current user access on NTFS, with independent readback checks. This is local access control, not encryption or protection from an administrator. Installation stops if it cannot enforce private state permissions. Captures contain real screens, and update pages embed screenshots. Optional [explicit pixel masks](data-masking.md) cover selected regions in rendered videos/previews/stills. Original media, raw screenshots and manifests remain unredacted working material. Automatic personal-data detection is not implemented. Match review to the user's audience and data requirements before sharing.

Adapters and walks are trusted JavaScript executed on the user's machine. The browser guard is not a sandbox for malicious scripts. HTTP method filtering does not inspect WebSocket message contents or prove server-side read-only semantics. Retain explicit host and read exceptions, production gates, and documented redirect limitations from project-adapters.md.

Clean managed installations check the official GitHub stable-release API and
download verified update assets in the background, normally once a day. Eligible
compatible patches may then download dependencies just as setup does. Requests
contain no project content, captures, credentials or usage events. Use
`aaron-demo update policy notify` for notifications without automatic installation,
or `aaron-demo update policy off` to disable automatic checks. Locally modified
source installations skip this automatic activity. See [updates](updates.md).

No publishing, messaging, analytics collection, or upload is part of the default flow.

The HyperFrames adapter renders locally with no account or renderer API key. It sets `HYPERFRAMES_NO_TELEMETRY=1` and `DO_NOT_TRACK=1`, uses the existing capture Chromium, and calls no cloud render, media generation, publish or authentication command. Composition assets are copied selectively into a private temporary project and removed on completion/failure. Preview requests are restricted to their local asset server. Original capture and narration assets are preserved.

Connecting to Housecut is optional. The CLI sends its device challenge and scoped credential only to the workspace origin chosen during connection. It reads team template settings and the optional logo. Captures, narration and movies stay local until a user chooses to upload a finished video to Housecut. Local project pins and cache files are separate from the device credential. See [team templates](demo-studio.md).
