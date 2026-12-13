# Website design decisions

Read this before visual or content changes to the website. It holds the current decisions
only: earlier states live in Git history, and approvals in the
[release notes](../docs/release-notes.md). Checks enforce the rest:
`scripts/verify-browser.mjs` (header, navigation, GitHub link, layering, motion and
reduced motion), `tests/site-inputs.test.mjs` (what the build may import, so the site never
needs Film's renderer) and `tests/readme-media.test.mjs` (README GIF budget).

## Identity

- Workflow Canvas: white surface, near-black Inter typography, cobalt blue accents and flat
  white/blue workflow art. Keep the page useful and restrained. English by default, with a
  working Chinese switch.
- The hero keeps the illustrated workflow graph for all five capabilities (Shape, Build,
  Verify, Demonstrate, Deliver): blue connectors, flat rounded nodes, illustrated document and
  video outputs. Animate it with a short one-time connection and node reveal, subtle hover
  feedback and an explicit replay control; reduced motion shows the fully drawn graph. No
  continuous decorative loops. Do not add a text-only list of links that repeats the
  capability directory.
- Explain Aaron Skills before showing output examples, with a compact capability directory
  and one fictional case with inspectable artifacts. Keep the finished Demo videos, cover
  library and video layouts. Capabilities can be used independently: show their roles
  without implying a required sequence. Navigation has one Skills entry.
- Availability is not a claim of universal quality or customer acceptance. Distinguish source
  previews and work in development from released bundles; a local illustrative example is not
  release evidence. Compare other projects by their documented focus with primary links,
  without exclusivity or untested superiority claims.

## Published assets

- Preserve the original published illustration files and URLs, which README assets depend
  on, but do not display them as homepage decoration. Use responsive WebP variants, keep
  README image payload small, and keep published URLs valid when regenerating content-hashed
  assets.
- Capture, Film and Share name the three Demo skills. Keep their slugs, documentation paths,
  artwork names and published image URLs.
- The English and Chinese READMEs share the Workflow Canvas identity: flat white/blue
  workflow art, a compact text directory of the released skills and the approved branded
  showcase covers. Keep example counts and voice and script capabilities aligned with the
  released website.
- `public/media/walkthrough-demo.gif` opens on an action and closes on the checked result. It
  stays a repository file served by the site, because the README loads it over plain HTTP.
  Check any replacement at the README's display width of 760 px, including a dense table
  frame, before publishing it.

## Video examples and narration

- Examples show finished narrated work, never silent cuts. Product-demo examples lead; the
  public blog is a content walkthrough. Show Official Product Demo separately from the five
  documented narrative purposes. Poster branding matches the restrained identity.
- The homepage introduction and the narrated examples use Aaron's own voice (Eleven v4, one
  pitch-preserving 1.2x pass) and a conversational first-person welcome: the work problem he
  met, the habits he collected and what he is building from them. Shared runtime voice
  defaults stay unchanged. Compare new voices and films locally, and keep them local until
  reviewed.
- Speech starts about 0.2 s after playback; add no silent lead-in when there is no opening
  sequence. Move captions and scene timing together and keep the selected narration take.
- A clear text button opens the introduction video. The Guided Video play symbol in the
  illustration is decorative and has no click overlay.
- Introduction and demonstration videos carry no AI Narration, Local Review, draft or other
  process labels unless the user asks for one. Provenance and review status stay in external
  QA records.

## Covers and video layouts

- A cover is a presentation opening slide: one large image or color block, a strong title, a
  restrained brand mark or subtitle, presenter and date. It has no website parts such as
  navigation, content cards or chapters. Extend the accepted geometric, photographic and
  sculptural styles with confident color and tactile materials. Keep the original generated
  PNGs and serve responsive WebP previews, keeping both sets of URLs.
- The gallery is a thumbnail gallery of image samples with family filters and search. Do not
  call the samples editable slide templates or runtime presets until that capability exists
  and is verified.
- Conversation is the default way to choose: recommend about three styles from the content,
  audience and supplied brand, accept a number, a name or a delegated choice, and reuse the
  configuration in the video. The web editor is optional and produces a copyable agent brief;
  never require a page, form or CLI.
- Masters live in the `cover-originals` pre-release and are mirrored in the ignored
  `.covers-masters/`. `scripts/covers.py` adds, removes, syncs and verifies them, and
  `src/covers.json` keeps each master's SHA-256 and byte size.
- Video layouts: six cover and body treatments consistent with the accepted cream and olive
  editorial preview, plus two unframed options, native video with a short bottom caption and
  native video with a modest transcript band. Keep the product large, with no large blank
  panel by default. Silent layout previews live in `/layouts`, apart from the narrated
  examples. Forma is a fictional, frontend-only demo, not an ERP screen.

## Presentation workspace

- One flow: cover choices above layout choices, then a preview of the selected cover followed
  by the selected example video, without separate preview toggles. Catalogs are multi-row,
  not carousels. Cover and body stay independent choices, and choosing only a cover works.
- Keep the demo title, company name, logo and cover colors immediately discoverable, with
  cover color adjustments and a preview of a supplied logo. Keep preview, choices and handoff
  close together with sticky context, and carry the selected configuration and logo into the
  handoff faithfully.
- The browser preview is illustrative: say how it differs from rendering a real video. Keep
  the legacy `/covers` and `/layouts` links and existing style query links working.

## Header

- The header's white surface keeps links legible; the cream background of Video layouts may
  stay beneath it. Use the classic circular GitHub Mark (Octicons), not the cat-shaped
  Phosphor icon.

## Housecut

Keep the five-capability graph and personal welcome. Introduce Housecut through a
fictional brief that readers can switch between audiences. Carry only the example
identifier, chosen audience and language into the planner. Keep private drafts,
account access and payments on the Housecut side. The planner is usable before
sign-in. Production uses the existing `/housecut` redirect.
