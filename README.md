# Investment Tracker for Vercel

This project runs the full tracker with private, per-account holdings, equity transactions, and history. It starts with an empty portfolio. The optional sample holdings are added from Settings. The standalone demo and Windows ZIP are separate packages.

## Set up

1. Import this repository into Vercel. Let Vercel detect Flask.
2. In the Vercel project, open **Storage**, choose **Supabase**, create a database and connect it to this project. Vercel adds the database settings by itself.
3. Redeploy. The tracker creates its private tables the first time it is opened.
4. Open the database in Supabase. In **Authentication → Users**, create and confirm an email/password account. Then disable new user sign-ups in the Auth settings. Password resets can be handled there too.
5. Open the site and sign in.

To use a Supabase project of your own instead, set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and `DATABASE_URL` (the **Transaction pooler** connection string, with special characters in the password URL-encoded) in Vercel's environment variables. `APP_ORIGIN` is optional: when it is set, requests are accepted only from that exact address.

For a custom domain, update `APP_ORIGIN` if you set it. Keep the database connection string in Vercel's environment settings. If you deploy a preview, use a separate database project for testing.

## Existing Windows data

The online app starts with a fresh database. Use **Export CSV** in the Windows app and **Import from file** online to transfer holding summaries. CSV does not transfer detailed equity trades or historical snapshots. Keep your Windows data and backups.

Online imports accept files up to 3 MiB. Sessions expire after 12 hours. The app uses Supabase email/password authentication and stores a hash of each web session token in Postgres. Holdings and history are stored by account. No registration page is exposed.
