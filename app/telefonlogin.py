"""
Log ind med telefonens fingeraftryk, ansigt eller kode (0.68.0): WebAuthn, også kaldet adgangsnøgler.

Uden nye pakker, som i besked.py: browseren giver den offentlige nøgle i et format, `cryptography`
læser, og resten er at prøve en underskrift. Den hemmelige nøgle forlader aldrig telefonen, og hverken
fingeraftryk eller ansigt når serveren: den får kun en underskrift på et tal, den selv lige har fundet på.

Har en bruger slået det til, er adgangskoden alene ikke nok. Bliver telefonen væk, nulstiller en anden
i familien login (se ny_adgangskode() i main.py), eller den, der har serveren (app/cli.py).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import threading
import time
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from fastapi import HTTPException, Request

ES256, RS256 = -7, -257
LEVETID = 300.0         # sekunder, fra der bliver spurgt, til telefonen har svaret
_ART = {"ny": 1, "ind": 2}
_HEMMELIG = secrets.token_bytes(32)
_brugte: dict[bytes, float] = {}        # {tal: udløber}, kun dem, en telefon HAR svaret på
_nulstillet: dict[int, float] = {}      # {bruger: hvornår}
_laas = threading.Lock()


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def ub64(s: str) -> bytes:
    try:
        return base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_", validate=True)
    except ValueError:
        raise HTTPException(400, "Telefonens svar kunne ikke læses. Prøv igen.") from None


def vaert(request: Request) -> str:
    """Navnet, nøglen hører til. En nøgle til én adresse kan ikke bruges på en anden, og det er hele værnet mod en falsk side."""
    return (request.url.hostname or "").lower()


def _segl(krop: bytes) -> bytes:
    return hmac.new(_HEMMELIG, krop, hashlib.sha256).digest()[:16]


def udfordring(art: str, user_id: int | None = None) -> str:
    """
    Et tal, der kun kan bruges én gang, kun til det her, og kun af den her bruger. Det bærer selv, hvad det er
    til, med appens segl på, og huskes først, når det er brugt: lå de spurgte i hukommelsen, kunne en fremmed
    med nogle tusind spørgsmål skubbe familiens ud, og så kunne ingen logge ind.
    """
    krop = struct.pack(">dBI", time.monotonic() + LEVETID, _ART[art], user_id or 0) + secrets.token_bytes(16)
    return b64(krop + _segl(krop))


def _indloes(tal: object, art: str) -> int | None:
    """Er det et tal, vi selv har lavet, til netop det her, og er det ikke brugt? Det er det bagefter."""
    raa, nu = ub64(tal) if isinstance(tal, str) else b"", time.monotonic()
    if len(raa) == 45 and hmac.compare_digest(_segl(raa[:29]), raa[29:]):
        udloeber, slags, bruger = struct.unpack(">dBI", raa[:13])
        with _laas:
            for x in (_brugte, _nulstillet):
                for k in [k for k, v in x.items() if v < nu - (LEVETID if x is _nulstillet else 0)]:
                    del x[k]
            if udloeber >= nu and slags == _ART[art] and raa not in _brugte and udloeber - LEVETID > _nulstillet.get(bruger, float("-inf")):
                _brugte[raa] = udloeber
                return bruger or None
    raise HTTPException(400, "Det tog for lang tid. Prøv igen.")


def glem(user_id: int) -> None:
    """Login er nulstillet: et svar, der er på vej fra den gamle telefon, gælder ikke."""
    with _laas:
        _nulstillet[user_id] = time.monotonic()


def _klientdata(raa: bytes, art: str, adresse: str) -> int | None:
    """
    Er det et svar på noget, VI lige har spurgt om, fra vores egen side? Tallet er brugt bagefter. `adresse` er den,
    nøglen er lavet til, og ikke det, kaldet selv siger, det går til: en side på et underdomæne må også bruge nøglen.
    """
    try:
        d = json.loads(raa)
        type_, tal, fra = d["type"], d["challenge"], urlsplit(d["origin"])
        host = (fra.hostname or "").lower()
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise HTTPException(400, "Telefonens svar kunne ikke læses. Prøv igen.") from None
    bruger = _indloes(tal, art)
    if (type_ != ("webauthn.create" if art == "ny" else "webauthn.get") or host != adresse
            or not (fra.scheme == "https" or host == "localhost") or d.get("crossOrigin") is True):
        raise HTTPException(400, "Svaret kom fra en anden side end den her.")
    return bruger


def _telefondata(raa: bytes, rp_id: str) -> int:
    """Hører svaret til den her adresse, og har telefonen set, at det er rette person? Returnerer tælleren."""
    if len(raa) < 37 or not hmac.compare_digest(raa[:32], hashlib.sha256(rp_id.encode()).digest()):
        raise HTTPException(400, "Svaret hører til en anden adresse.")
    # 0x01: nogen rørte telefonen. 0x04: med fingeraftryk, ansigt eller kode. Det sidste er det, der gør den til mere end en ting, man kan finde.
    if raa[32] & 0x05 != 0x05:
        raise HTTPException(400, "Telefonen har ikke spurgt om fingeraftryk, ansigt eller kode. Slå skærmlås til på den, og prøv igen.")
    return int.from_bytes(raa[33:37], "big")


def _noegle(spki: bytes, alg: int):
    try:
        n = serialization.load_der_public_key(spki)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        n = None
    if (alg == ES256 and isinstance(n, ec.EllipticCurvePublicKey) and isinstance(n.curve, ec.SECP256R1)) or (
            alg == RS256 and isinstance(n, rsa.RSAPublicKey) and n.key_size >= 2048):
        return n
    raise HTTPException(400, "Den slags nøgle kan appen ikke bruge.")


def til_ny(user_id: int, navn: str, mail: str, haandtag: bytes, kendte: list[str], request: Request) -> dict:
    """Det, browseren skal have for at lave en nøgle. Binære felter er base64url; siden laver dem om."""
    return {"challenge": udfordring("ny", user_id), "rp": {"id": vaert(request), "name": "AllergiScan"},
            "user": {"id": b64(haandtag), "name": mail, "displayName": navn},
            "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in (ES256, RS256)],
            "excludeCredentials": [{"type": "public-key", "id": k} for k in kendte],
            "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"},
            "attestation": "none", "timeout": int(LEVETID * 1000)}


def til_login(request: Request, user_id: int | None = None, kendte: list[str] | tuple = ()) -> dict:
    return {"challenge": udfordring("ind", user_id), "rpId": vaert(request), "userVerification": "required",
            "allowCredentials": [{"type": "public-key", "id": k} for k in kendte], "timeout": int(LEVETID * 1000)}


def tjek_ny(request: Request, user_id: int, id_: str, klientdata: str, telefondata: str, offentlig: str, alg: int) -> tuple[str, int]:
    """(nøglens nummer, tælleren), når den kan gemmes."""
    if _klientdata(ub64(klientdata), "ny", vaert(request)) != user_id:
        raise HTTPException(400, "Det tog for lang tid. Prøv igen.")
    raa, cred = ub64(telefondata), ub64(id_)
    taeller = _telefondata(raa, vaert(request))
    n = int.from_bytes(raa[53:55], "big") if len(raa) >= 55 else 0
    if not raa[32] & 0x40 or not 16 <= n <= 1023 or raa[55:55 + n] != cred:
        raise HTTPException(400, "Telefonens svar kunne ikke læses. Prøv igen.")
    _noegle(ub64(offentlig), alg)
    return b64(cred), taeller


def tjek_ind(klientdata: str, telefondata: str, underskrift: str, *, offentlig: str, alg: int, rp_id: str,
             taeller: int, user_id: int) -> int:
    """Er underskriften lavet af NETOP den nøgle, på NETOP det tal? Returnerer den nye tæller."""
    raa_k, raa_t = ub64(klientdata), ub64(telefondata)
    til = _klientdata(raa_k, "ind", rp_id)
    if til is not None and til != user_id:
        raise HTTPException(401, "Det er en anden konto end den, du skrev.")
    ny = _telefondata(raa_t, rp_id)
    noegle, data = _noegle(ub64(offentlig), alg), raa_t + hashlib.sha256(raa_k).digest()
    try:
        if alg == ES256:
            noegle.verify(ub64(underskrift), data, ec.ECDSA(hashes.SHA256()))
        else:
            noegle.verify(ub64(underskrift), data, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise HTTPException(401, "Telefonens login passer ikke. Prøv igen.") from None
    # De fleste telefoner tæller ikke (0). Tæller den, og går den baglæns, er nøglen kopieret.
    if (ny or taeller) and ny <= taeller:
        raise HTTPException(401, "Telefonens login passer ikke. Bed en anden i familien om at nulstille dit login.")
    return ny
