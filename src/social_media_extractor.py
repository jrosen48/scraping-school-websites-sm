"""Extract social media links from HTML content."""

import re
import logging
from typing import List, Dict, Any, Optional, Set
from urllib.parse import urlparse, urljoin
from bs4 import BeautifulSoup
import tldextract

from .config import SOCIAL_MEDIA_PATTERNS, SOCIAL_MEDIA_DOMAINS

logger = logging.getLogger(__name__)


class SocialMediaExtractor:
    """Extract social media links from HTML content."""

    def __init__(self):
        # Compile regex patterns for efficiency
        self.compiled_patterns = {}
        for platform, patterns in SOCIAL_MEDIA_PATTERNS.items():
            self.compiled_patterns[platform] = [
                re.compile(pattern, re.IGNORECASE) for pattern in patterns
            ]

        # Set of social media domains for quick lookup
        self.social_domains = SOCIAL_MEDIA_DOMAINS

    def extract_from_html(self, html: str, base_url: str) -> Dict[str, Any]:
        """
        Extract all links and identify social media links from HTML.

        Args:
            html: Raw HTML content
            base_url: Base URL for resolving relative links

        Returns:
            Dictionary with 'social_media_links', 'all_links', and metadata
        """
        soup = BeautifulSoup(html, "lxml")

        all_links = []
        social_media_links = []
        seen_urls: Set[str] = set()

        # Extract links from <a> tags
        for anchor in soup.find_all("a", href=True):
            href = anchor.get("href", "").strip()
            if not href:
                continue

            # Resolve relative URLs
            try:
                full_url = urljoin(base_url, href)
            except Exception:
                continue

            # Skip non-HTTP links
            if not full_url.startswith(("http://", "https://")):
                continue

            # Skip duplicates
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            # Get link text
            link_text = anchor.get_text(strip=True)[:200]  # Limit length

            # Parse domain
            extracted = tldextract.extract(full_url)
            domain = f"{extracted.domain}.{extracted.suffix}".lower()

            # Check if social media
            is_social, platform = self._is_social_media_url(full_url, domain)

            link_data = {
                "url": full_url,
                "domain": domain,
                "link_text": link_text,
                "is_social_media": is_social,
                "found_in_href": True,
            }

            all_links.append(link_data)

            if is_social:
                social_media_links.append({
                    **link_data,
                    "platform": platform,
                })

        # Also search for social media URLs in text content (not just hrefs)
        text_social_links = self._extract_from_text(soup.get_text())
        for link in text_social_links:
            if link["url"] not in seen_urls:
                seen_urls.add(link["url"])
                link["found_in_href"] = False
                social_media_links.append(link)
                all_links.append(link)

        # Deduplicate and clean social media links
        social_media_links = self._deduplicate_social_links(social_media_links)

        return {
            "social_media_links": social_media_links,
            "all_links": all_links,
            "total_links": len(all_links),
            "social_media_count": len(social_media_links),
            "platforms_found": list(set(link["platform"] for link in social_media_links)),
        }

    def _is_social_media_url(self, url: str, domain: str) -> tuple[bool, Optional[str]]:
        """Check if URL is a social media link and identify platform."""
        # Quick domain check first
        if domain in self.social_domains:
            platform = self._get_platform_from_domain(domain)
            return True, platform

        # Check against compiled patterns
        for platform, patterns in self.compiled_patterns.items():
            for pattern in patterns:
                if pattern.search(url):
                    return True, platform

        return False, None

    def _get_platform_from_domain(self, domain: str) -> str:
        """Get platform name from domain."""
        domain_to_platform = {
            "facebook.com": "facebook",
            "fb.com": "facebook",
            "fb.me": "facebook",
            "twitter.com": "twitter",
            "x.com": "twitter",
            "instagram.com": "instagram",
            "instagr.am": "instagram",
            "youtube.com": "youtube",
            "youtu.be": "youtube",
            "linkedin.com": "linkedin",
            "tiktok.com": "tiktok",
            "pinterest.com": "pinterest",
            "snapchat.com": "snapchat",
            "vimeo.com": "vimeo",
            "flickr.com": "flickr",
        }
        return domain_to_platform.get(domain, domain.split(".")[0])

    def _extract_from_text(self, text: str) -> List[Dict[str, Any]]:
        """Extract social media URLs from plain text content."""
        links = []
        seen = set()

        for platform, patterns in self.compiled_patterns.items():
            for pattern in patterns:
                matches = pattern.findall(text)
                for match in matches:
                    url = match if match.startswith("http") else f"https://{match}"
                    url = url.rstrip("/")

                    if url not in seen:
                        seen.add(url)
                        extracted = tldextract.extract(url)
                        domain = f"{extracted.domain}.{extracted.suffix}".lower()

                        links.append({
                            "url": url,
                            "domain": domain,
                            "link_text": None,
                            "is_social_media": True,
                            "platform": platform,
                        })

        return links

    def _deduplicate_social_links(self, links: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Deduplicate social media links, preferring those with link text."""
        by_url = {}
        for link in links:
            url = self._normalize_social_url(link["url"])
            if url not in by_url:
                by_url[url] = link
            elif link.get("link_text") and not by_url[url].get("link_text"):
                # Prefer version with link text
                by_url[url] = link

        return list(by_url.values())

    def _normalize_social_url(self, url: str) -> str:
        """Normalize social media URL for deduplication."""
        # Remove trailing slashes
        url = url.rstrip("/")

        # Remove tracking parameters
        if "?" in url:
            url = url.split("?")[0]

        # Normalize protocol
        if url.startswith("http://"):
            url = "https://" + url[7:]

        return url.lower()

    def extract_social_media_meta_tags(self, html: str) -> Dict[str, str]:
        """Extract social media info from meta tags."""
        soup = BeautifulSoup(html, "lxml")
        meta_info = {}

        # Open Graph tags
        og_mappings = {
            "og:site_name": "site_name",
            "og:title": "title",
            "og:description": "description",
            "og:image": "image",
            "og:url": "canonical_url",
        }

        for og_prop, key in og_mappings.items():
            tag = soup.find("meta", property=og_prop)
            if tag and tag.get("content"):
                meta_info[key] = tag["content"]

        # Twitter card tags
        twitter_mappings = {
            "twitter:site": "twitter_handle",
            "twitter:creator": "twitter_creator",
        }

        for twitter_name, key in twitter_mappings.items():
            tag = soup.find("meta", attrs={"name": twitter_name})
            if tag and tag.get("content"):
                meta_info[key] = tag["content"]

        return meta_info


class LinkCleaner:
    """Clean and normalize extracted links."""

    # Known tracking parameters to remove
    TRACKING_PARAMS = {
        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
        "fbclid", "gclid", "ref", "ref_", "source", "mc_cid", "mc_eid",
    }

    @classmethod
    def clean_url(cls, url: str) -> str:
        """Remove tracking parameters and normalize URL."""
        from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

        parsed = urlparse(url)

        # Remove tracking parameters
        params = parse_qs(parsed.query)
        cleaned_params = {
            k: v for k, v in params.items()
            if k.lower() not in cls.TRACKING_PARAMS
        }

        # Rebuild URL
        clean_query = urlencode(cleaned_params, doseq=True)
        cleaned = parsed._replace(query=clean_query)

        return urlunparse(cleaned)

    @classmethod
    def extract_social_handle(cls, url: str, platform: str) -> Optional[str]:
        """Extract the social media handle/username from a URL."""
        parsed = urlparse(url)
        path = parsed.path.strip("/")

        if not path:
            return None

        # Platform-specific extraction
        if platform == "twitter":
            # twitter.com/username
            parts = path.split("/")
            if parts:
                return parts[0] if not parts[0].startswith("@") else parts[0][1:]

        elif platform == "facebook":
            # facebook.com/pagename or facebook.com/pages/xxx/id
            parts = path.split("/")
            if parts and parts[0] != "pages":
                return parts[0]
            elif len(parts) >= 3:
                return parts[2]

        elif platform == "instagram":
            # instagram.com/username
            parts = path.split("/")
            if parts:
                return parts[0]

        elif platform == "youtube":
            # youtube.com/@username or youtube.com/channel/xxx or youtube.com/user/xxx
            if path.startswith("@"):
                return path[1:].split("/")[0]
            parts = path.split("/")
            if len(parts) >= 2 and parts[0] in ["channel", "user", "c"]:
                return parts[1]

        elif platform == "linkedin":
            # linkedin.com/company/name or linkedin.com/school/name
            parts = path.split("/")
            if len(parts) >= 2:
                return parts[1]

        elif platform == "tiktok":
            # tiktok.com/@username
            if path.startswith("@"):
                return path[1:].split("/")[0]

        return path.split("/")[0] if path else None
