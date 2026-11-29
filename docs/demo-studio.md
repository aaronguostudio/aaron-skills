# Team templates in Housecut

Open [Housecut](https://skills.aaronguo.com/housecut) and install the full Aaron Skills runtime 1.3.0 or later. To start your own workspace, sign in, save a brand kit and publish a template. Free early access includes three seats and a library for finished films. If a colleague invited you, sign in with the invited email and accept under **Workspaces** to open **Local agent** with your assigned template.

Under **Local agent**, run the displayed connection command once per OS account and workspace, then enter the code from your terminal in the browser. The device credential grants read access to published templates for 90 days.

When asked to film a demo with the team template, resolve it before rendering:

```sh
aaron-demo studio resolve --project <existing-local-run-directory>
aaron-demo render <passed-capture> --presentation <resolved-presentation-path> --cover --out <output.mp4>
```

Use the path returned by the first command. A project pins its first approved version and logo. A new project receives the current published version. For disconnected revisions of a pinned project, explicitly use `resolve --offline`. Previously downloaded files remain on the computer. For a new cut, provide the real passed capture first. Review the resulting MP4 before choosing an upload in the web library.

`aaron-demo studio status` checks online access. `aaron-demo studio disconnect` revokes access and removes the local credential. The browser can also revoke a device or remove a member. The normal credential store is the OS keychain. A headless user may expressly choose an owner-only file with `--file-credential`.
