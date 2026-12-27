FROM python:3.11-slim
WORKDIR /srv/sample-shop
COPY shop.py ./
RUN mkdir data && chown nobody data
ENV PYTHONUNBUFFERED=1
USER nobody
EXPOSE 8100
CMD ["python", "shop.py"]
