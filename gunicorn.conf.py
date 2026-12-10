# Gunicorn reads this file on its own: it sits in the folder gunicorn starts in
# (Render's start command is `gunicorn app:app --bind 0.0.0.0:$PORT`).
#
# timeout: gunicorn kills any request that runs longer than this (its default is
# 30 s). Approving a mixed order places it with up to three vendors in ONE
# request (Gelato, Printful, and Printify, which needs several seconds before it
# accepts "send to production"), builds the business-card PDF and emails the
# receipt with pictures. On Render's free plan (0.1 CPU) that can pass 30 s, and
# a kill half way leaves some vendors ordered, the rest not, and no receipt.
# (Added 2026-12-10, before the first live test order.)
timeout = 120
graceful_timeout = 30
