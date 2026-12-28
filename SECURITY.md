# Security

## Reporting a problem

Please do not open a public issue. Use
[a private report](https://github.com/heindelmaximilian-ui/bpy-compat/security/advisories/new) and include the smallest file that
shows the problem. You will get an answer within 14 days, and credit in the release notes if you want it. Fixes go into
the newest release; older ones are not maintained.

## What bpy-compat promises

Add-ons are untrusted input. bpy-compat is meant to be safe to run on any of them:

- It parses add-on code and never imports or runs it.
- From a ZIP file it unpacks only `.py` files and `blender_manifest.toml`, only into a temporary folder that is deleted
  afterwards, and refuses more than 200 MB.
- It opens no network connections and has no dependencies.
- The web page checks files inside the browser. Its content security policy only allows connections to the page itself
  and to the server it loads Python from.

A file that breaks one of these promises is a security problem. A file that makes bpy-compat crash or take very long is
an ordinary bug: please open an issue.
