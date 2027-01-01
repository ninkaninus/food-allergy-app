"""
Besked på telefonen, når noget venter på svar (0.40.0).

Web Push, uden nye pakker: krypteringen er RFC 8291 oven på `cryptography`, som
PyJWT i forvejen har med, og prøves mod RFC'ens egne tal i tests/test_besked.py.

Hvad der forlader huset: et ANTAL, krypteret til den ene telefon, og adressen på
beskedtjenesten (Google, Apple, Mozilla, Microsoft). Aldrig et varenavn, en
stregkode eller et allergen.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import threading
import time
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .db import DATA_DIR, SessionLocal
from .models import BeskedModtager, User, Varsel, now

# Hvem tjenesten kan skrive til, hvis vi opfører os forkert. Kravet er en adresse;
# repoet er offentligt og siger ikke andet, end det gør i forvejen.
KONTAKT = os.getenv("BESKED_KONTAKT", "https://github.com/ninkaninus/food-allergy-app")
# Fem varer i træk er ÉN besked: der ventes, til der har været ro så længe. Men
# aldrig længere end LOFT, ellers kom der ingen, mens hun blev ved.
RO = dt.timedelta(minutes=float(os.getenv("BESKED_RO_MIN", "3")))
LOFT = dt.timedelta(minutes=15)
# Så mange telefoner kan én bruger have. Den ældste ryger.
MAKS_PR_BRUGER = 5

_VAERTER = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
_ENDER_PAA = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")


def tilladt(adresse: str) -> bool:
    """
    Kun de fire tjenester, browserne bruger. Adressen kommer fra telefonen, og uden
    det her kunne en bruger få serveren til at kalde hvad som helst på hjemmenettet.
    """
    # Kun synlige ASCII-tegn: et nul-tegn slap igennem her og væltede afsendelsen.
    if not adresse or any(not 33 <= ord(c) <= 126 or c == "\\" for c in adresse):
        return False
    try:
        u = urlsplit(adresse)
        vaert, port = (u.hostname or "").lower(), u.port
    except ValueError:
        return False
    return (u.scheme == "https" and port in (None, 443) and u.username is None
            and (vaert in _VAERTER or vaert.endswith(_ENDER_PAA)))


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def ub64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _punkt(noegle) -> bytes:
    return noegle.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


_laas = threading.Lock()


def _noegle() -> ec.EllipticCurvePrivateKey:
    """Appens egen nøgle. Laves første gang og ligger på serveren, kun til ejeren."""
    fil = DATA_DIR / "besked-noegle.pem"
    with _laas:
        if fil.exists():
            return serialization.load_pem_private_key(fil.read_bytes(), None)
        ny = ec.generate_private_key(ec.SECP256R1())
        pem = ny.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                               serialization.NoEncryption())
        # Skrives færdig, FØR den får sit navn: en tom fil efter et strømsvigt ville
        # ellers slå beskederne ihjel for altid.
        halv = fil.with_suffix(".ny")
        halv.unlink(missing_ok=True)
        with os.fdopen(os.open(halv, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(pem)
            f.flush()
            os.fsync(f.fileno())
        halv.replace(fil)
        return ny


def offentlig_noegle() -> str:
    return b64(_punkt(_noegle().public_key()))


def krypter(klar: bytes, p256dh: str, auth: str, *, _privat=None, _salt: bytes | None = None) -> bytes:
    """RFC 8291 (aes128gcm). De to sidste argumenter er kun til RFC'ens eget eksempel."""
    modtager = ub64(p256dh)
    offentlig = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), modtager)
    privat = _privat or ec.generate_private_key(ec.SECP256R1())
    min_ = _punkt(privat.public_key())
    salt = _salt or os.urandom(16)

    def hkdf(noegle: bytes, s: bytes, info: bytes, n: int) -> bytes:
        return HKDF(hashes.SHA256(), n, s, info).derive(noegle)

    ikm = hkdf(privat.exchange(ec.ECDH(), offentlig), ub64(auth), b"WebPush: info\0" + modtager + min_, 32)
    cek = hkdf(ikm, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = hkdf(ikm, salt, b"Content-Encoding: nonce\0", 12)
    return (salt + (4096).to_bytes(4, "big") + bytes([len(min_)]) + min_
            + AESGCM(cek).encrypt(nonce, klar + b"\x02", None))


def gyldig(p256dh: str, auth: str) -> bool:
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ub64(p256dh))
        return len(ub64(auth)) == 16
    except ValueError:
        return False


def send(m: BeskedModtager, indhold: dict) -> str:
    """"sendt", "væk" (telefonen findes ikke mere) eller "fejl"."""
    if not tilladt(m.adresse):
        return "væk"
    u = urlsplit(m.adresse)
    bevis = jwt.encode({"aud": f"https://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": KONTAKT},
                       _noegle(), algorithm="ES256")
    try:
        r = httpx.post(
            m.adresse,
            content=krypter(json.dumps(indhold).encode(), m.p256dh, m.auth),
            headers={
                "Authorization": f"vapid t={bevis}, k={offentlig_noegle()}",
                "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                # Et døgn: er telefonen slukket længere, er antallet alligevel et andet.
                "TTL": "86400", "Urgency": "normal", "Topic": "mangler-svar",
            },
            timeout=10, follow_redirects=False,
        )
    except httpx.HTTPError as e:
        print(f"besked kom ikke afsted til {u.hostname}: {type(e).__name__}", flush=True)
        return "fejl"
    if r.status_code < 300:
        return "sendt"
    # Kun tjenestens navn og tallet. Før stod der intet, og så kunne ingen se hvorfor.
    print(f"besked afvist af {u.hostname}: {r.status_code}", flush=True)
    return "væk" if r.status_code in (404, 410) else "fejl"


def varsl(db: Session, hh_id: int, ean: str, fra: User) -> None:
    """Der er kommet noget, nogen måske skal svare på. Kalderen gemmer."""
    db.add(Varsel(household_id=hh_id, product_ean=ean, fra_user_id=fra.id,
                  created_at=now().replace(tzinfo=None)))


def _send_til(db: Session, m: BeskedModtager, indhold: dict) -> str:
    # Én telefon må ikke koste de andre deres besked, uanset hvad der går galt.
    try:
        svar = send(m, indhold)
    except Exception as e:
        print(f"besked til én telefon fejlede: {type(e).__name__}", flush=True)
        return "fejl"
    if svar == "væk":
        db.execute(update(BeskedModtager).where(BeskedModtager.id == m.id).values(doed_at=now().replace(tzinfo=None)))
        db.commit()
    return svar


def ryd_op_og_send(venter, nu: dt.datetime | None = None) -> int:
    """
    Er der ro på, så send. `venter(db, husstand)` er stregkoderne på »Mangler svar«
    lige nu: er en vare besvaret imens, er der intet at sige.

    Man får aldrig besked om det, man selv har sendt.
    """
    nu = nu or now().replace(tzinfo=None)
    sendt = 0
    with SessionLocal() as db:
        varsler = db.scalars(select(Varsel).order_by(Varsel.created_at)).all()
        if not varsler or (nu - varsler[-1].created_at < RO and nu - varsler[0].created_at < LOFT):
            return 0
        # Væk FØR der sendes. Går noget galt undervejs, er en tabt besked bedre end
        # den samme hvert halve minut.
        sager = [(v.household_id, v.product_ean, v.fra_user_id) for v in varsler]
        db.execute(delete(Varsel).where(Varsel.id.in_([v.id for v in varsler])))
        db.commit()
        for hh_id in {h for h, _, _ in sager}:
            paa_listen = venter(db, hh_id)
            for m, bruger in db.execute(
                select(BeskedModtager, User).join(User, User.id == BeskedModtager.user_id)
                .where(BeskedModtager.doed_at.is_(None), User.household_id == hh_id, User.active.is_(True), User.role.in_(("curator", "admin")))
            ).all():
                antal = len({e for h, e, fra in sager if h == hh_id and fra != bruger.id and e in paa_listen})
                if antal and _send_til(db, m, {"antal": antal}) == "sendt":
                    sendt += 1
    return sendt


def start(venter) -> None:
    """Én tråd, der ser efter hvert halve minut. Appen kører som én proces."""
    def loekke() -> None:
        while True:
            time.sleep(30)
            try:
                ryd_op_og_send(venter)
            except Exception as e:      # kun typen: en adresse hører ikke til i loggen
                print(f"besked fejlede: {type(e).__name__}", flush=True)

    threading.Thread(target=loekke, daemon=True, name="besked").start()
