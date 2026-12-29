# HOUSE needs only Python: no packages are installed and nothing is fetched at run time.
#   docker build -t house .
#   docker run --rm --network none house demo
#   docker run --rm --network none -v "$PWD/out:/house/results" house bench --agent random   (out: writable by uid 1000)
FROM python:3.13-slim
RUN useradd --uid 1000 --create-home house
WORKDIR /house
COPY --chown=house house_env.py ./
COPY --chown=house house_sim house_sim
COPY --chown=house catalog catalog
COPY --chown=house tasks tasks
RUN mkdir -p reports results && chown house /house reports results
USER house
ENTRYPOINT ["python3", "-m", "house_sim"]
CMD ["demo"]
