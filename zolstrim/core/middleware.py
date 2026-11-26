"""Politique de securite du contenu (CSP) du portail client.

Appliquee uniquement a la page d'accueil (le portail) : il n'a ni script ni style en ligne, donc on
peut tout interdire sauf ses propres fichiers et les polices Google. L'admin Django n'est pas concerne.
Fonctionne sur n'importe quel hebergement (Vercel, Caddy, ...) puisque l'en-tete vient de Django.
"""

PORTAL_CSP = (
    "default-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; script-src 'self'; connect-src 'self'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'self'"
)


class PortalCSPMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path == "/":
            response.headers.setdefault("Content-Security-Policy", PORTAL_CSP)
        return response
