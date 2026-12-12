"""Looking a paper up, with the three registries played by a dictionary.
Nothing here touches the network."""

import pytest
from conftest import STUDENT1

from reading import metadata

CROSSREF = {"message": {
    "title": ["A Synthetic Study of Tracing"],
    "author": [{"given": "Ada", "family": "Placeholder"}, {"name": "The Example Group"}],
    "issued": {"date-parts": [[2023, 5]]},
    "container-title": ["Invented Conference"],
}}
DATACITE = {"data": {"attributes": {
    "titles": [{"title": "A Synthetic Preprint"}],
    "creators": [{"givenName": "Bo", "familyName": "Example"}, {"name": "Sample, Cy"}],
    "publicationYear": 2024,
    "publisher": "Invented Repository",
}}}


@pytest.fixture()
def registry(monkeypatch):
    """{url prefix: (status, body)}; every call is recorded."""
    answers, calls = {}, []

    def fake_get(url):
        calls.append(url)
        for prefix, answer in answers.items():
            if url.startswith(prefix):
                return answer
        return 0, None

    monkeypatch.setattr(metadata, "_get", fake_get)
    monkeypatch.setenv("READING_CONTACT_EMAIL", "contact@example.edu")
    return answers, calls


@pytest.mark.parametrize("pasted, found", [
    ("10.5555/TEST.0001", ("doi", "10.5555/test.0001")),
    ("https://doi.org/10.5555/test.0001.", ("doi", "10.5555/test.0001")),
    ("see (doi:10.5555/test.0001)", ("doi", "10.5555/test.0001")),
    ("2301.01234", ("arxiv", "2301.01234")),
    ("arXiv:2301.01234v3", ("arxiv", "2301.01234")),
    ("https://arxiv.org/pdf/2301.01234v2", ("arxiv", "2301.01234")),
    ("10.48550/arXiv.2301.01234", ("arxiv", "2301.01234")),
    ("https://example.com/a-paper", None),
    ("", None),
])
def test_what_is_recognised_in_what_was_pasted(pasted, found):
    assert metadata.identify(pasted) == found


def test_a_crossref_doi_is_one_request(registry):
    answers, calls = registry
    answers["https://api.crossref.org/works/10.5555%2Ftest.0001"] = (200, CROSSREF)
    assert metadata.lookup("https://doi.org/10.5555/test.0001") == {
        "title": "A Synthetic Study of Tracing", "authors": "Ada Placeholder, The Example Group", "year": 2023,
        "venue": "Invented Conference", "meta_source": "crossref", "doi": "10.5555/test.0001", "arxiv_id": "",
        "url": "https://doi.org/10.5555/test.0001",
    }
    assert calls == ["https://api.crossref.org/works/10.5555%2Ftest.0001?mailto=contact%40example.edu"]


def test_a_crossref_404_asks_who_registered_it_then_datacite(registry):
    answers, calls = registry
    answers["https://api.crossref.org/"] = (404, None)
    answers["https://doi.org/ra/10.5555"] = (200, [{"DOI": "10.5555", "RA": "DataCite"}])
    answers["https://api.datacite.org/dois/10.5555%2Ftest.0002"] = (200, DATACITE)
    record = metadata.lookup("10.5555/test.0002")
    assert (record["title"], record["authors"], record["year"], record["venue"], record["meta_source"]) == (
        "A Synthetic Preprint", "Bo Example, Sample, Cy", 2024, "Invented Repository", "datacite")
    assert len(calls) == 3


def test_a_doi_nobody_registered_is_not_found(registry):
    answers, calls = registry
    answers["https://api.crossref.org/"] = (404, None)
    answers["https://doi.org/ra/"] = (200, [{"DOI": "10.5555", "status": "DOI does not exist"}])
    assert metadata.lookup("10.5555/test.0003") is None
    assert len(calls) == 2  # DataCite is not asked


def test_an_arxiv_id_goes_straight_to_datacite_without_its_version(registry):
    answers, calls = registry
    answers["https://api.datacite.org/dois/10.48550%2FarXiv.2301.01234"] = (200, DATACITE)
    record = metadata.lookup("arXiv:2301.01234v4")
    assert (record["arxiv_id"], record["doi"], record["venue"], record["url"]) == ("2301.01234", "", "arXiv", "https://arxiv.org/abs/2301.01234")
    assert calls == ["https://api.datacite.org/dois/10.48550%2FarXiv.2301.01234"]


def test_any_failure_is_just_not_found(registry):
    answers, _ = registry
    assert metadata.lookup("10.5555/test.0004") is None  # the network is down
    answers["https://api.crossref.org/"] = (500, None)
    assert metadata.lookup("10.5555/test.0004") is None
    answers["https://api.crossref.org/"] = (200, {"message": {"title": []}})
    assert metadata.lookup("10.5555/test.0004") is None
    answers["https://api.crossref.org/"] = (200, {"unexpected": True})
    assert metadata.lookup("10.5555/test.0004") is None


def test_a_url_someone_typed_is_never_fetched(registry):
    _, calls = registry
    assert metadata.lookup("https://example.com/internal/admin") is None
    assert calls == []


def test_the_lookup_fills_the_form_and_a_failed_one_keeps_the_identifier(client, registry):
    answers, _ = registry
    answers["https://api.crossref.org/works/10.5555%2Ftest.0001"] = (200, CROSSREF)
    found = client.post("/log/lookup", data={"identifier": "10.5555/test.0001"}, headers=STUDENT1)
    assert found.status_code == 200 and 'value="A Synthetic Study of Tracing"' in found.text
    assert 'name="meta_source" value="crossref"' in found.text

    missing = client.post("/log/lookup", data={"identifier": "10.5555/test.0009"}, headers=STUDENT1)
    assert missing.status_code == 200 and "Could not look that up" in missing.text
    assert 'name="doi" value="10.5555/test.0009"' in missing.text

    nothing = client.post("/log/lookup", data={"identifier": "a paper about loops"}, headers=STUDENT1)
    assert "No DOI or arXiv id" in nothing.text


def test_looking_up_a_paper_the_lab_has_says_who_read_it(client, registry):
    from conftest import STUDENT2, log

    log(client, STUDENT2, n=1)
    answers, _ = registry
    answers["https://api.crossref.org/"] = (200, CROSSREF)
    page = client.post("/log/lookup", data={"identifier": "10.5555/test.0001"}, headers=STUDENT1).text
    assert "Already read by" in page and "student2" in page and 'name="paper_id"' in page
