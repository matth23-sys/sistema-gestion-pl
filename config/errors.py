from django.shortcuts import render


def permission_denied(request, exception):
    return render(request, 'errors/status.html', {'code': 403, 'message': 'Access denied.'}, status=403)


def not_found(request, exception):
    return render(request, 'errors/status.html', {'code': 404, 'message': 'Page not found.'}, status=404)


def server_error(request):
    return render(request, 'errors/status.html', {'code': 500, 'message': 'Internal server error.'}, status=500)
