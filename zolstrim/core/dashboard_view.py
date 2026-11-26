"""Vue Django qui sert le tableau de bord admin personnalisé."""
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render


@staff_member_required(login_url="/")
def dashboard(request):
    return render(request, "dashboard.html")
