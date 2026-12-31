# The code runner: where the coding agent's commands run (server.py). It has no network, so the libraries a task may
# need are installed here; compose.yaml runs it read-only, as a user without privileges, with its working folders on a
# volume, which takes /workspace's owner and mode when it is made, and the projects' root folders at /projects. `file` tells what an attached file is; unzip, 7zip
# and poppler-utils open archives and PDFs; xlrd reads .xls and python-oxmsg Outlook .msg, olefile the streams of any
# other old Office file; fonts-noto-cjk draws Chinese, Japanese and Korean text, in a chart or a PDF page that embeds no
# font. LibreOffice, without its windows, converts .doc and .ppt to files those libraries read and any Office file to
# PDF. Its extension cache is a link into /var, which a command cannot read (sandbox.py): the folder takes the link's
# place.
FROM python:3.15-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends file unzip 7zip poppler-utils fonts-noto-cjk \
        libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui && rm -rf /var/lib/apt/lists/* \
    && cache=/usr/lib/libreoffice/share/uno_packages/cache && kept=$(readlink -f $cache) && rm $cache && cp -a $kept $cache \
    && pip install --no-cache-dir numpy==2.5.5 pandas==3.1.1 openpyxl==3.1.5 xlrd==2.0.2 olefile==0.47 python-oxmsg==0.0.2 python-docx==1.2.0 python-pptx==1.0.2 pillow==13.0.0 pillow-heif==1.8.1 pypdfium2==5.15.2 \
    && useradd --uid 1000 --no-create-home --home-dir /workspace runner \
    && install -d -o runner -g runner -m 0700 /workspace && install -d /projects

COPY server.py sandbox.py /opt/code-runner/
USER runner
WORKDIR /workspace
EXPOSE 8080
CMD ["python", "-I", "/opt/code-runner/server.py"]
