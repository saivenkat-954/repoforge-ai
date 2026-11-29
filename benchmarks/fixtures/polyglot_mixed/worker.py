def load_report(request):
    # TODO: sanitize report path
    return open(request.filename).read()
