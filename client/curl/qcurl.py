"""cURL's setup for the process (Yamagi's curl/qcurl.c).

pycurl links libcurl itself, so there's no library to find and load (the
C's cl_libcurl cvar) and no function pointers to connect.

Copyright (C) 2018 Yamagi; GPL version 2 or later.
"""

import pycurl

from common import clientserver

# libcurl's global initialisation is for the whole process, so its flag is
# module state
initialized = False


def init() -> None:
    global initialized
    clientserver.printf("------- curl initialization -------\n")
    assert not initialized, "cURL already initialized?!"
    clientserver.printf("Using %s\n", pycurl.version)
    pycurl.global_init(pycurl.GLOBAL_NOTHING)
    initialized = True
    clientserver.printf("------------------------------------\n\n")


def shutdown() -> None:
    global initialized
    if initialized:
        clientserver.printf("Shutting down curl.\n")
        pycurl.global_cleanup()
        initialized = False
