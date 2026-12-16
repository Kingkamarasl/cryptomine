from rest_framework.pagination import PageNumberPagination


class DefaultPagination(PageNumberPagination):
    """Page-number pagination with a hard ceiling.

    The ceiling matters: without it a client can request page_size=1000000 on
    the ledger endpoint and exhaust memory or scrape the full transaction book.
    """

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200
