# Email OTP setup

Student and administrator login use email and password only. OTP is not part of login.

Email OTP remains available only for optional alternate-email verification in the account security settings.
For local development, set `OTP_EMAIL_BACKEND=console`; verification codes are printed to the backend log only while
`PAYMENT_MODE=sandbox`.

For Gmail SMTP:

```env
OTP_EMAIL_BACKEND=smtp
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=sender@gmail.com
SMTP_PASSWORD=<Google app password>
SMTP_SECURITY=starttls
```

Use a Google app password, not the account password. SSL is available with `SMTP_SECURITY=ssl`.

Alternate-email verification codes expire after 5 minutes and are single-use. Five wrong attempts lock a
challenge. Only an HMAC-SHA256 hash of each code is stored.

Verified alternate emails are optional. Adding one requires the current password and verification by the new address.

Registration binds an account to a USN and email but does not prove ownership of that USN.
