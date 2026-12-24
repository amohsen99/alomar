# ==============================================================================
# Alomar Custom Odoo Community Dockerfile
# Use this when your custom/third-party modules require external Python libraries
# ==============================================================================
ARG ODOO_VERSION=20.0
FROM odoo:${ODOO_VERSION}

USER root

# Copy and install python dependencies
COPY requirements.txt /tmp/requirements.txt
RUN if [ -s /tmp/requirements.txt ]; then \
        pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements.txt; \
    fi

# Fix Odoo 20 core web_tour crash on plain HTTP origins where navigator.clipboard is undefined
RUN python3 -c "import pathlib; p = pathlib.Path('/usr/lib/python3/dist-packages/odoo/addons/web_tour/static/src/tour_helpers/tour_helpers_clipboard.js'); \
    s = p.read_text() if p.exists() else ''; \
    s = s.replace('window.navigator.clipboard.writeText;', 'window.navigator.clipboard?.writeText;'); \
    s = s.replace('window.navigator.clipboard.writeText =', 'if (window.navigator.clipboard) window.navigator.clipboard.writeText ='); \
    p.write_text(s) if p.exists() else None"

# Revert to unprivileged odoo user
USER odoo
