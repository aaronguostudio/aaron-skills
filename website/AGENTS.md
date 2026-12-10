# Website instructions

Run the local server yourself and open the preview in the browser available to this
environment. Do not give the user server-start instructions when you can run it.

Read [DESIGN.md](DESIGN.md) before visual or content changes, and record durable design
decisions there, not here. Use the Product Design plugin's `get-context` skill when the
visual source is unclear or no longer matches the current goal. When implementing from a
selected generated mock, treat that image as the source of truth for layout, component
anatomy, density, spacing, color, typography, visible content, and hierarchy.

Keep `npm run verify` offline; network checks such as `npm run test:cover-masters` stay
separate. The `cover-originals` release is an asset store: keep it a pre-release so update
clients and `update-assets.yml` never treat it as a software version.
