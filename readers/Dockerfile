# One image for every portal's Lambda: Playwright's Chromium plus the Lambda runtime client.
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble
WORKDIR /app
COPY readers/requirements.txt .
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt
COPY readers/reader.py /app/
# The same image runs the daily slot builder (slots/lambda_run.py) and the daily
# classifier (articles/lambda_run.py), so the rules and their config travel with it.
COPY slots /app/slots
COPY articles /app/articles
# The daily refresh (tools/lambda_run.py) rebuilds the week, publishes the JSON and
# deploys the page with the Cloudflare API, so it needs the calculator, the tools
# and the page's static files. All small; the image is carried by Playwright.
COPY weekly /app/weekly
COPY tools /app/tools
# The daily refresh also merges the newest labels into the calibration panel's pool.
COPY calib/build.py calib/build_pool.py /app/calib/
COPY site/index.html site/robots.txt site/_headers site/sitemap.xml /app/site/
COPY config/portals.json config/weights.json config/roster.json config/ministries_en.json config/election_days.json /app/config/
ENV HOME=/tmp PORTALS_FILE=/app/config/portals.json PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
ENTRYPOINT ["python3", "-m", "awslambdaric"]
CMD ["reader.handler"]
