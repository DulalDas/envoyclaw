# Example: gotrek.world

gotrek.world is a custom PHP site on a MilesWeb cPanel account (not
WordPress), so there is no wp-login or post editor to drive. Content is
changed by editing files (trails.json, pages), which is a cPanel job.
So the useful setup is `cpanel` + `health`, not browser login/post flows.

1. Merge `gotrek.config.json` into config.json. Fill `user` with the
   cPanel username. Create an API token in cPanel (Security > Manage API
   Tokens) and export it as `MILESWEB_CPANEL_TOKEN` on the machine that
   runs EnvoyClaw. Shared hosts sometimes disable tokens; the error says so.
2. Read checks (run at once):
   - `health https://gotrek.world`
   - `cpanel milesweb Cron list_cron`
   - `cpanel milesweb Fileman list_files dir=/home/USER/gotrek.world`
3. Back up before any delete: `cpanel backup milesweb`.
4. Changes preview first, then `cpanel confirm <id>`.
5. Daily check: `flow schedule daily 07:30 :: run ...` is for browser
   flows; for health use a heartbeat job that runs `health https://gotrek.world`.
6. If a WordPress-style blog is added later, add a `flow_sites` entry
   (login_url /wp-login.php, #user_login, #user_pass, #wp-submit,
   success_url_contains /wp-admin); post flows need the Classic Editor
   (Gutenberg is block-based and not form-fillable).
