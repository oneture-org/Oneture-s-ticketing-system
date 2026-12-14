FROM ghcr.io/frappe/helpdesk@sha256:e05c8ed3cae16486d242c8bafba7d1ddeaedf1b57efca8f27c7b95914aa2531c
COPY --chown=frappe:frappe . /home/frappe/frappe-bench/apps/oneture_email
RUN /home/frappe/frappe-bench/env/bin/python -m pip install --no-cache-dir setuptools && /home/frappe/frappe-bench/env/bin/python -m pip install --no-deps --no-build-isolation -e /home/frappe/frappe-bench/apps/oneture_email
