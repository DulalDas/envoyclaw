# Site editor

Preview first. Nothing changes until you send `apply <id>`.

- `edit <site> <path> :: <what to change>` reads the live file, asks the
  model for the new full file, stores a pending change and replies with
  a diff and a change id. The site is not touched.
- `apply <id>` is your explicit OK. It re-reads the live file (refuses
  if it changed since the preview), saves a backup under
  `<home>/edit-backups/<id>.orig`, writes, re-reads to check the bytes,
  checks the site URL still answers 200, and restores the original on
  any failure.
- `rollback <id>` puts the original back (refuses if the file changed
  again after the apply).
- `edits` lists changes and their status.

`apply` and `rollback` are refused unless the id comes from a stored
preview. Only text files (html, css, js, json, txt, xml, md, php, svg)
up to 60 KB, inside the site's docroot. `.htaccess` and dotfiles are
blocked, and a proposed file under half the original size is refused.

## Configure a site

No site configured means nothing can be edited. In `config.json`:

```json
"sites": {
  "gotrek": {"backend": "cpanel", "host": "cpanel.example.com",
             "user": "cpuser", "docroot": "/home/cpuser/public_html/gotrek.world",
             "token_env": "ENVOYCLAW_CPANEL_TOKEN_GOTREK",
             "url": "https://gotrek.world"}
}
```

The cPanel API token (cPanel > Manage API Tokens, limit it to the
Fileman functions if your host allows) goes in the service environment
file as the variable named by `token_env`, never in the repo or config.
A `"backend": "local", "root": "/path"` site works for files on the
same machine.
