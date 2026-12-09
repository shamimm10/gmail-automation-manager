# Google OAuth Setup — what YOU must provide

The app cannot work with real Gmail until you do this. There is no shortcut:
**each Gmail owner must consent individually on Google's consent screen.**
No passwords, no automated login, no CAPTCHA/OTP bypass — ever.

## 1. Create a Google Cloud project (free)
1. Go to https://console.cloud.google.com/ → create a project (e.g. `gmail-automation-manager`).
2. Enable the **Gmail API**: APIs & Services → Library → search "Gmail API" → Enable.
3. APIs & Services → OAuth consent screen:
   - User type: **External** (for personal Gmail accounts).
   - Fill app name, support email, developer contact.
   - Scopes — add only these (least privilege):
     - `https://www.googleapis.com/auth/gmail.readonly`
     - `https://www.googleapis.com/auth/gmail.modify`
     - `https://www.googleapis.com/auth/gmail.send` (only because the Send module needs it; remove it if you never send)
   - Test users: while the app is in **Testing** publishing status, add each Gmail
     address you want to connect as a test user. (Testing-mode refresh tokens
     expire after 7 days — for real use, submit the app for **Production**
     publishing / verification; Google may require verification for sensitive scopes.)
4. APIs & Services → Credentials → Create Credentials → OAuth client ID →
   Application type **Web application** → Authorized redirect URI:
   `http://localhost:8000/api/oauth/callback` (for local testing; for a cloud
   host, use `https://YOUR-DOMAIN/api/oauth/callback` and update `GOOGLE_REDIRECT_URI`).
5. Copy the **Client ID** and **Client secret** into `.env`:
   `GOOGLE_CLIENT_ID=…`, `GOOGLE_CLIENT_SECRET=…`

## 2. Encryption key
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
Put the output in `.env` as `ENCRYPTION_KEY=…`. **Never commit `.env`.**
Store the key separately from the database backup (password manager / secret store).
Losing it means stored refresh tokens cannot be decrypted — accounts must re-authorize.

## 3. Connect an account
1. Start the app, import the account (CSV or manual).
2. `GET /api/oauth/authorize?account_id=N` (or the dashboard's Authorize button) →
   open the returned URL **as the owner of that Gmail account** → consent.
3. Google redirects to `/api/oauth/callback` → the refresh token is encrypted
   and stored; the account becomes `connected`.
4. Disconnect any time: dashboard / `POST /api/oauth/disconnect/{id}` + revoke at
   https://myaccount.google.com/permissions

## 4. Quotas & verification (honest notes)
- Gmail API is free within quota; the default per-user quota is generous for
  5–10 accounts. Watch usage at `/api/admin/quota`.
- Sending: personal Gmail ~500/day, Workspace ~2,000/day. The app caps at
  200/day per sender by default and throttles to 10/min — it never bypasses these.
- If Google flags the OAuth app as unverified, users see a warning screen.
  Production use of `gmail.modify` / `gmail.send` (sensitive scopes) requires
  Google verification — budget days/weeks for that, and keep the app in Testing
  with test users until then.
