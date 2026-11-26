"""Faux serveurs SasPay et Fapshi pour tester les paiements en local, sans compte ni cle (DJANGO_DEBUG=1).

    python manage.py fake_providers          # ecoute sur http://127.0.0.1:8899

Reglages .env correspondants :
    SASPAY_API_KEY=sk_test_fake  SASPAY_WEBHOOK_SECRET=whsec_test_secret
    FAPSHI_API_USER=user_fake    FAPSHI_API_KEY=FAK_TEST_fake
    SASPAY_BASE_URL=http://127.0.0.1:8899/saspay   FAPSHI_BASE_URL=http://127.0.0.1:8899/fapshi

Les formes de requetes et de reponses suivent leurs documentations ; ce ne sont pas les vrais services.
"""
import json
import re
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

STATE = {}        # id -> {"state", "net", "charged"}
REQUESTS = []     # (methode, chemin, en-tetes, corps)
FLAGS = {"reject": False}
IDEMPOTENT = {}
LAST = []         # ids dans l'ordre de creation



class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_POST(self):
        body = self._body()
        REQUESTS.append(("POST", self.path, dict(self.headers), body))
        if self.path == "/saspay/payments/softpay/":
            if self.headers.get("Authorization") != "Bearer sk_test_fake":
                return self._send(401, {"success": False, "error": {"message": "Cle invalide", "code": "invalid_key"}, "code": 401})
            if FLAGS["reject"]:
                return self._send(422, {"success": False, "error": {"message": "Reseau inactif", "code": "invalid_method"}, "code": 422})
            key = self.headers.get("Idempotency-Key")
            if key in IDEMPOTENT:
                return self._send(*IDEMPOTENT[key])
            missing = [f for f in ("amount", "currency", "country", "customer", "network") if f not in body]
            if missing or not all(k in body["customer"] for k in ("email", "first_name", "last_name", "phone")):
                return self._send(400, {"success": False, "error": {"amount": ["requis"]}, "code": 400})
            pid = str(uuid.uuid4())
            STATE[pid] = {"state": "PENDING"}
            LAST.append(pid)
            if body["network"] == "orange_cm":      # corps plat, comme les exemples de la doc
                reply = (201, {"message": "Payment pushed successfully", "id": pid, "status": "PENDING",
                               "checkout_url": f"https://pay.saspay.test/{pid}"})
            else:                                   # enveloppe {success, data, code}, comme l'introduction
                reply = (201, {"success": True, "code": 201,
                               "data": {"id": pid, "status": "PENDING", "checkout_url": ""}})
            if key:
                IDEMPOTENT[key] = reply
            return self._send(*reply)
        if self.path == "/control/latest":         # pilotage depuis les tests du front
            if not LAST:
                return self._send(409, {"error": "no payment yet"})
            STATE[LAST[-1]].update(body)
            return self._send(200, {"id": LAST[-1], **STATE[LAST[-1]]})
        if self.path == "/fapshi/direct-pay":
            if self.headers.get("apiuser") != "user_fake" or self.headers.get("apikey") != "FAK_TEST_fake":
                return self._send(401, {"message": "Unauthorized"})
            if FLAGS["reject"] or not re.fullmatch(r"6\d{8}", str(body.get("phone", ""))) or body.get("amount", 0) < 100:
                return self._send(400, {"message": "Invalid request"})
            tid = "FT" + uuid.uuid4().hex[:12]
            STATE[tid] = {"state": "PENDING", "amount": body["amount"]}
            LAST.append(tid)
            return self._send(200, {"message": "Request sent", "transId": tid, "dateInitiated": "2026-11-07"})
        self._send(404, {"message": "not found"})

    def do_GET(self):
        if self.path == "/control/requests":
            return self._send(200, [{"path": r[1], "body": r[3]} for r in REQUESTS if r[0] == "POST"])
        REQUESTS.append(("GET", self.path, dict(self.headers), None))
        match = re.fullmatch(r"/saspay/payments/([^/]+)/verify/", self.path)
        if match:
            item = STATE.get(match.group(1))
            if not item:
                return self._send(404, {"success": False, "error": {"message": "introuvable", "code": "not_found"}, "code": 404})
            return self._send(200, {"success": True, "code": 200, "data": {
                "id": match.group(1), "status": item["state"], "requested_amount": "900.00",
                "net_amount": item.get("net"), "debited_amount": item.get("charged"), "fee_charge_mode": "ADD_ON"}})
        match = re.fullmatch(r"/fapshi/payment-status/([^/]+)", self.path)
        if match:
            item = STATE.get(match.group(1))
            if not item:
                return self._send(404, {"message": "Transaction not found"})
            return self._send(200, {"transId": match.group(1), "status": item["state"],
                                    "amount": item.get("charged", item.get("amount"))})
        self._send(404, {"message": "not found"})


class Command(BaseCommand):
    help = "Lance de faux serveurs SasPay et Fapshi (developpement uniquement)."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8899)

    def handle(self, *args, port, **options):
        if not settings.DEBUG:
            raise CommandError("fake_providers ne tourne qu'en developpement (DJANGO_DEBUG=1).")
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.stdout.write(self.style.SUCCESS(f"Faux SasPay et Fapshi sur http://127.0.0.1:{port} (Ctrl+C pour arreter)"))
        self.stdout.write("Apres avoir clique sur « Payer » dans le portail, dis comment le paiement se termine :")
        self.stdout.write("  python manage.py fake_result orange-success    (reussi, circuit Orange / SasPay)")
        self.stdout.write("  python manage.py fake_result mtn-success       (reussi, circuit MTN / Fapshi)")
        self.stdout.write("  python manage.py fake_result failed            (echec)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            self.stdout.write("Arret.")
