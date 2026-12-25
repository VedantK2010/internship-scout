"""Crustdata endpoints used by the scout (API version 2025-11-01)."""
import os

from .sources import Result, SourceClient

PERSON_FIELDS = [
    "basic_profile.name", "basic_profile.headline", "basic_profile.location.country", "basic_profile.location.city",
    "experience.employment_details.current.title", "experience.employment_details.current.name",
    "research_profiles.designation", "research_profiles.affiliated_organisation",
    "research_profiles.verified_email_domain", "research_profiles.website", "research_profiles.profile_url",
    "research_profiles.research_interests", "research_profiles.citations_count.all",
    "research_profiles.citations_count.recent",
    "research_profiles.articles.title", "research_profiles.articles.publication_year",
    "research_profiles.metadata.last_scraped_source",
    "social_handles.professional_network_identifier.profile_url",
]
JOB_FIELDS = ["job_details.title", "job_details.url", "job_details.workplace_type", "company.basic_info.name",
              "company.basic_info.primary_domain", "location.raw", "location.country", "metadata.date_added",
              "content.description"]


class Crustdata:
    def __init__(self, client: SourceClient, cfg: dict):
        self.client = client
        self.base = cfg["crustdata"]["base_url"].rstrip("/")
        self.headers = {"authorization": f"Bearer {os.environ.get('CRUSTDATA_API_KEY', '')}",
                        "content-type": "application/json", "x-api-version": cfg["crustdata"]["api_version"]}

    def _post(self, endpoint, payload, not_found=None) -> Result:
        return self.client.call(endpoint, "POST", self.base + endpoint, payload, self.headers, not_found)

    def people(self, filters: dict, limit: int) -> Result:
        # Most-cited first: the default order is arbitrary, so the leading researchers in an area could be missed.
        return self._post("/person/search", {"filters": filters, "fields": PERSON_FIELDS, "limit": limit,
                                             "sorts": [{"field": "research_profiles.citations_count.recent",
                                                        "order": "desc"}]},
                          not_found=lambda d: not (d or {}).get("profiles"))

    def jobs(self, filters: dict, limit: int) -> Result:
        return self._post("/job/search", {"filters": filters, "fields": JOB_FIELDS, "limit": limit,
                                          "sorts": [{"field": "metadata.date_added", "order": "desc"}]},
                          not_found=lambda d: not (d or {}).get("job_listings"))

    def search(self, query: str) -> Result:
        # Result links are Google redirects that cannot be fetched, so the scout uses titles and snippets only.
        return self._post("/web/search/live", {"query": query},
                          not_found=lambda d: isinstance(d, dict) and not d.get("results"))

    def fetch(self, url: str) -> Result:
        return self._post("/web/enrich/live", {"urls": [url]},
                          not_found=lambda d: isinstance(d, list) and not any((x or {}).get("success") for x in d))
