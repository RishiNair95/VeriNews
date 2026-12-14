from datetime import datetime, timedelta, timezone

from news_compare import stories
from news_compare.models import Article
from news_compare.pipeline import group_by_outlet

CLUSTER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Top stories</title>
<item>
  <title>Canada and India cut tariffs - BBC</title>
  <link>https://news.google.com/rss/articles/LEAD1?oc=5</link>
  <pubDate>Sat, 13 Dec 2026 03:36:30 GMT</pubDate>
  <description>&lt;ol&gt;&lt;li&gt;&lt;a href="https://news.google.com/rss/articles/LEAD1?oc=5" target="_blank"&gt;Canada and India cut tariffs&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;BBC&lt;/font&gt;&lt;/li&gt;&lt;li&gt;&lt;a href="https://news.google.com/rss/articles/REL2?oc=5" target="_blank"&gt;It&amp;#39;s a done deal: Goyal on &amp;amp; trade pact&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;The Hindu&lt;/font&gt;&lt;/li&gt;&lt;li&gt;&lt;a href="https://news.google.com/rss/articles/REL3?oc=5" target="_blank"&gt;India-Canada CEPA explained&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;ET Government&lt;/font&gt;&lt;/li&gt;&lt;/ol&gt;</description>
  <source url="https://www.bbc.com">BBC</source>
</item>
<item>
  <title>A single story - Some Paper</title>
  <link>https://news.google.com/rss/articles/SOLO?oc=5</link>
  <pubDate>Sat, 13 Dec 2026 01:00:00 GMT</pubDate>
  <description>&lt;a href="https://news.google.com/rss/articles/SOLO?oc=5"&gt;A single story&lt;/a&gt;</description>
  <source url="https://somepaper.in">Some Paper</source>
</item>
</channel></rss>"""

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def art(title, outlet="X", hours_ago=1, url=None):
    return Article(source_api="google_news", url=url or f"https://news.google.com/rss/articles/{abs(hash(title))}",
                   title=title, outlet_domain="", outlet_name=outlet, time=NOW - timedelta(hours=hours_ago))


def test_parse_clusters_reads_google_groups():
    ss = stories.parse_clusters(CLUSTER_XML)
    assert len(ss) == 2
    s = ss[0]
    assert s.grouped_by == "google"
    assert s.lead.title == "Canada and India cut tariffs"  # " - BBC" suffix stripped
    assert [a.outlet_label for a in s.articles] == ["BBC", "The Hindu", "ET Government"]  # lead not repeated
    assert s.articles[1].title == "It's a done deal: Goyal on & trade pact"  # entities decoded
    assert all(a.url.startswith("https://news.google.com/") for a in s.articles)  # every item linked
    assert s.articles[1].time is None  # Google gives no time for related items: don't invent one
    assert len(ss[1].articles) == 1


def test_cluster_by_headline_groups_same_event_and_keeps_others_apart():
    arts = [
        art("President Murmu gives assent to Delimitation Bills linked to women's reservation", "India Today"),
        art("FIR registered against protesters over Delimitation Bill", "The Hindu"),
        art("President gives assent to delimitation bills for women's quota", "Business Standard"),
        art("Delimitation bill becomes law after President's assent", "Scroll"),
        art("Nagaland Assembly ratifies delimitation bill", "NIE"),
    ]
    ss = stories.cluster_by_headline(arts, "delimitation bill")
    sizes = sorted(len(s.articles) for s in ss)
    assert sizes == [1, 1, 3]
    big = next(s for s in ss if len(s.articles) == 3)
    assert big.lead.outlet_label == "India Today"  # feed order kept, first article leads
    assert {a.outlet_label for a in big.articles} == {"India Today", "Business Standard", "Scroll"}
    assert all(s.grouped_by == "headlines" for s in ss)


def test_topic_words_alone_do_not_merge_stories():
    arts = [art("RBI repo rate: banks raise FD rates"), art("RBI repo rate: what economists expect next year")]
    assert len(stories.cluster_by_headline(arts, "RBI repo rate")) == 2


def test_headline_tokens():
    assert stories.headline_tokens("The States ratify Bills!", ignore={"bill"}) == {"state", "ratify"}


def test_sort_stories():
    old = stories.Story([art("a", hours_ago=10)], rank=0)
    new = stories.Story([art("b", hours_ago=1)], rank=1)
    assert stories.sort_stories([new, old], "top") == [old, new]
    assert stories.sort_stories([old, new], "newest") == [new, old]


def test_time_ago():
    assert stories.time_ago(None) == ""
    assert stories.time_ago(NOW - timedelta(seconds=10), NOW) == "just now"
    assert stories.time_ago(NOW - timedelta(minutes=1), NOW) == "1 minute ago"
    assert stories.time_ago(NOW - timedelta(hours=5), NOW) == "5 hours ago"
    assert stories.time_ago(NOW - timedelta(days=1, hours=2), NOW) == "yesterday"
    assert stories.time_ago(NOW - timedelta(days=3), NOW) == "3 days ago"
    assert stories.time_ago(NOW - timedelta(days=30), NOW) == "13 Nov 2026"


def test_story_id_is_stable_and_follows_the_lead():
    a, b = art("Lead headline", url="https://news.google.com/rss/articles/A"), art("Other", url="https://x/B")
    assert stories.Story([a, b]).id == stories.Story([a]).id != stories.Story([b, a]).id
    assert len(stories.Story([a]).id) == 12


def test_clustering_ties_break_the_same_way_regardless_of_float_noise():
    # Three pairs with exactly equal similarity: the later pair in feed order joins first, every time.
    arts = [art("alpha beta gamma one"), art("alpha beta gamma two"), art("delta epsilon zeta three"),
            art("delta epsilon zeta four")]
    ss = stories.cluster_by_headline(arts)
    assert sorted(len(s.articles) for s in ss) == [2, 2]


def test_outlets_without_domain_group_by_name():
    groups = group_by_outlet([art("a", "The Hindu"), art("b", "The Hindu"), art("c", "BBC")])
    assert set(groups) == {"the hindu", "bbc"}
