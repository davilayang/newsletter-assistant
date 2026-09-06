FROM python:3.13-slim
# datasette-pretty-json: formats JSON-valued cells (topic_attrs, llm_events).
# Pinned <1.0: on 1.0a38 every datasette-dashboards page 500s with
# AttributeError: 'Datasette' object has no attribute 'permission_allowed'.
RUN pip install --no-cache-dir "datasette<1.0" datasette-dashboards datasette-pretty-json
EXPOSE 8081
ENTRYPOINT ["datasette"]
