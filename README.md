# Investment Tracker for Vercel

This project runs the full tracker with private, per-account holdings, equity transactions, and history. It starts with an empty portfolio. The optional sample holdings are added from Settings. The standalone demo and Windows ZIP are separate packages.

## Set up

The tracker stores its data in Supabase and needs no secret settings in Vercel. `app.py` holds the project's URL and publishable key, which are public by design: the database only answers the functions in `schema.sql`, for a signed-in session.

1. Import this repository into Vercel. Let Vercel detect Flask.
2. In your Supabase project, run `schema.sql` in the SQL Editor.
3. In **Authentication → Users**, add your email/password account with **Auto Confirm User** ticked. After that first account, the database refuses any other registration.
4. Open the site and sign in.

To use another Supabase project, set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` in Vercel. `APP_ORIGIN` is optional: when it is set, changes are accepted only from that exact address.

## Existing Windows data

The online app starts with a fresh database. Use **Export CSV** in the Windows app and **Import from file** online to transfer holding summaries. CSV does not transfer detailed equity trades or historical snapshots. Keep your Windows data and backups.

Online imports accept files up to 3 MiB. Sessions expire after 12 hours. The app uses Supabase email/password authentication and stores a hash of each web session token in Postgres. Holdings and history are stored by account. No registration page is exposed.
