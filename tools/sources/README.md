# Wiki sources

Serves the PDFs behind the wiki's citations at `/tools/sources/<ref-id>.pdf`,
behind the lab-tools gate, so only approved lab members can open them. The
wiki's provenance modal (`src/components/wiki/ProvenanceModal.astro`) reads
them from here. See `tools/README.md` for how a tool is built and deployed.

## The PDFs are not in the repository

They are copyrighted papers. On a development machine they sit in
`literature/<module>/<ref-id>.pdf`, which git ignores. The server reads them
from this tool's data folder. After adding or replacing sources, copy them up:

```bash
rsync -av --include='*.pdf' --exclude='*' literature/qualitative/ \
  ascend3.cs.vt.edu:<tools data root>/sources/
```

`<tools data root>` is the per-tool `/data` folder the runner keeps (see
"Where things live" in `tools/README.md`). File names must stay
`<ref-id>.pdf`, with the id from `src/data/references.json`.

## Keeping the site in step

`npm run provenance` records which sources have a PDF and where each quoted
passage is (`src/data/provenance.json`, committed). A citation whose source is
recorded there offers the modal. If the PDF is missing on the server, the
citation behaves as a plain link and opens the publisher page.

## Try it locally

```bash
SOURCES_DIR=literature/qualitative PORT=8080 python3 tools/sources/server.py
curl -I localhost:8080/gale-2013.pdf
```
