FROM pgvector/pgvector:pg17@sha256:7ae6051efd0e60444282c27c7e141af07f322ce033300e727a49c3dd11075e38

COPY infra/postgres/init/001_extensions.sql /docker-entrypoint-initdb.d/001_extensions.sql

RUN chmod 0444 /docker-entrypoint-initdb.d/001_extensions.sql
