"""Print fresh values for JWT_SECRET and FERNET_KEY (paste them into .env). Nothing is written to disk."""
import secrets

from cryptography.fernet import Fernet

print("JWT_SECRET=" + secrets.token_urlsafe(48))
print("FERNET_KEY=" + Fernet.generate_key().decode())
