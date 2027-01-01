from __future__ import annotations

from rca.contracts.ids import make_chunk_id, make_source_id
from rca.contracts.nodes import Edge, EdgeKind, Node, NodeKind
from rca.contracts.revisions import IngestStatus, SourceRevision
from rca.store.graph_store import GraphStore


def test_graph_store_upserts_and_queries_nodes(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")

    source_id = make_source_id("note", "Store Test")
    chunk_id = make_chunk_id(source_id, 0)

    store.upsert_node(
        Node(id=source_id, kind=NodeKind.note, title="Store Test", text="research continuity")
    )
    store.upsert_node(
        Node(id=chunk_id, kind=NodeKind.chunk, title="Store Test #1", text="continuity memory")
    )
    store.upsert_edge(Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains))

    node = store.get_node(source_id)
    hits = store.search_nodes("continuity")
    edges = store.list_edges(source_id)

    assert node is not None
    assert node.title == "Store Test"
    assert any(hit.id == chunk_id for hit in hits)
    assert len(edges) == 1


def test_graph_store_tokenizes_multiword_queries(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")

    source_id = make_source_id("pdf", "jampacker-paper")
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Jampacker Paper",
            text="The Fault Recovery Module improves reliability in JamPacker.",
        )
    )

    hits = store.search_nodes("What does the Fault Recovery Module do in JamPacker?")

    assert hits
    assert hits[0].id == source_id


def test_graph_store_like_underscore_is_literal(tmp_path) -> None:
    """_ in a search token must match a literal underscore, not any character."""
    store = GraphStore(tmp_path / "graph.sqlite3")

    exact_id = make_source_id("pdf", "bert-base-uncased")
    wild_id = make_source_id("pdf", "bertx-base-uncased")

    store.upsert_node(
        Node(id=exact_id, kind=NodeKind.paper, title="bert_base_uncased model", text=None)
    )
    store.upsert_node(
        Node(id=wild_id, kind=NodeKind.paper, title="bertXbase uncased model", text=None)
    )

    hits = store.search_nodes("bert_base_uncased")
    hit_ids = [h.id for h in hits]

    assert exact_id in hit_ids, "exact underscore title should match"
    assert wild_id not in hit_ids, "_ in token must not act as SQL wildcard matching bertXbase"


def test_graph_store_fts5_returns_ranked_results(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")

    source_id = make_source_id("pdf", "fault-recovery-paper")
    distractor_id = make_source_id("pdf", "irrelevant-paper")

    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Fault Recovery Module for JamPacker",
            text="The fault recovery module improves execution reliability.",
        )
    )
    store.upsert_node(
        Node(
            id=distractor_id,
            kind=NodeKind.paper,
            title="Unrelated Planning Paper",
            text="This paper discusses scene graphs and planning.",
        )
    )

    hits = store.search_nodes("fault recovery module", limit=5)

    assert hits
    assert hits[0].id == source_id
    assert distractor_id not in [hit.id for hit in hits[:1]]


def test_graph_store_like_search_remains_available_for_reference(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")

    source_id = make_source_id("pdf", "like-reference-paper")
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Reference LIKE Search Paper",
            text="This text mentions fault recovery and jam packing.",
        )
    )

    hits = store.search_nodes_like("fault recovery", limit=5)

    assert hits
    assert hits[0].id == source_id


def test_graph_store_create_schema_populates_fts_index(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")
    source_id = make_source_id("pdf", "fts-rebuild-paper")
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="FTS Rebuild Paper",
            text="The rebuild path should repopulate the fts table.",
        )
    )

    with store.connect() as connection:
        connection.execute("DELETE FROM nodes_fts")

    store.create_schema()

    with store.connect() as connection:
        fts_rows = connection.execute("SELECT count(*) FROM nodes_fts").fetchone()[0]

    assert fts_rows == 1


def test_graph_store_revision_lookups_and_chunk_cleanup(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")
    source_id = make_source_id("note", "Versioned Note")
    chunk_ids = [make_chunk_id(source_id, 0), make_chunk_id(source_id, 1)]

    store.upsert_node(Node(id=source_id, kind=NodeKind.note, title="Versioned", text="alpha"))
    for chunk_id in chunk_ids:
        store.upsert_node(
            Node(id=chunk_id, kind=NodeKind.chunk, title=chunk_id, text="chunk content")
        )
        store.upsert_edge(Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains))

    first = SourceRevision(
        source_id=source_id,
        revision_number=store.next_revision_number(source_id),
        ingest_status=IngestStatus.created,
        path="/tmp/versioned-note.md",
        ingest_name="versioned-note",
        title="Versioned",
        file_sha256="file-a",
        content_sha256="content-a",
    )
    store.insert_source_revision(first)

    second = SourceRevision(
        source_id=source_id,
        revision_number=store.next_revision_number(source_id),
        ingest_status=IngestStatus.unchanged,
        path="/tmp/renamed-note.md",
        ingest_name="renamed-note",
        title="Renamed",
        file_sha256="file-b",
        content_sha256="content-a",
    )
    store.insert_source_revision(second)

    latest = store.find_latest_revision_for_source(source_id)
    by_file = store.find_revision_by_file_hash("file-a")
    by_content = store.find_revision_by_content_hash("content-a")
    by_name = next(store.find_revisions_by_ingest_name("renamed-note", "note"))
    deleted = store.delete_source_chunks(source_id)

    assert latest is not None
    assert latest.revision_number == 2
    assert by_file is not None
    assert by_file.revision_id == first.revision_id
    assert by_content is not None
    assert by_content.revision_id == second.revision_id
    assert by_name is not None
    assert by_name.revision_id == second.revision_id
    assert deleted == chunk_ids
    assert store.list_source_chunk_ids(source_id) == []
    assert store.get_node(chunk_ids[0]) is None


def test_graph_store_replace_source_chunks_atomic_is_consistent(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")
    source_id = make_source_id("note", "Atomic Test")
    old_chunk_ids = [make_chunk_id(source_id, index) for index in range(3)]

    store.upsert_node(Node(id=source_id, kind=NodeKind.note, title="Atomic", text="v1"))
    for chunk_id in old_chunk_ids:
        store.upsert_node(Node(id=chunk_id, kind=NodeKind.chunk, title=chunk_id, text="old"))
        store.upsert_edge(Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains))

    new_source = Node(id=source_id, kind=NodeKind.note, title="Atomic", text="v2")
    new_chunk_ids = [make_chunk_id(source_id, index) for index in range(2)]
    new_nodes = [
        Node(id=chunk_id, kind=NodeKind.chunk, title=chunk_id, text="new")
        for chunk_id in new_chunk_ids
    ]
    new_edges = [
        Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains)
        for chunk_id in new_chunk_ids
    ]

    returned_old = store.replace_source_chunks_atomic(source_id, new_source, new_nodes, new_edges)

    assert set(returned_old) == set(old_chunk_ids)
    assert store.list_source_chunk_ids(source_id) == new_chunk_ids
    for old_chunk_id in set(old_chunk_ids) - set(new_chunk_ids):
        assert store.get_node(old_chunk_id) is None
    for new_chunk_id in new_chunk_ids:
        assert store.get_node(new_chunk_id) is not None
    latest_source = store.get_node(source_id)
    assert latest_source is not None
    assert latest_source.text == "v2"


def test_graph_store_replace_source_chunks_atomic_handles_empty_existing(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")
    source_id = make_source_id("note", "Fresh")
    source_node = Node(id=source_id, kind=NodeKind.note, title="Fresh", text="body")
    chunk_id = make_chunk_id(source_id, 0)
    chunk_node = Node(id=chunk_id, kind=NodeKind.chunk, title="Fresh #1", text="body")
    edge = Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains)

    old_ids = store.replace_source_chunks_atomic(source_id, source_node, [chunk_node], [edge])

    assert old_ids == []
    assert store.list_source_chunk_ids(source_id) == [chunk_id]


def test_list_source_titles_returns_sources_only(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")
    source_id = make_source_id("pdf", "A Survey")
    store.upsert_node(Node(id=source_id, kind=NodeKind.paper, title="A_Survey"))
    store.upsert_node(
        Node(id=make_chunk_id(source_id, 0), kind=NodeKind.chunk, title="A_Survey #1", text="x")
    )

    assert store.list_source_titles() == {source_id: "A_Survey"}


def test_is_introduced_finds_the_name_a_paper_gives_itself(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")
    texts = {
        "own": ["We present MoMa-LLM.", "x", "MoMa-LLM plans.", "MoMa-LLM's wins."],
        "often": ["x", "x"] + ["RobLM plans"] * 15,  # named after its opening
        "users": ["We use GPT-4", "GPT-4 again"] + ["x", "SayPlan"] * 14,
        "users2": ["We use GPT-4", "GPT-4 again"],  # 4 mentions, but in two papers
    }
    for paper, chunks in texts.items():
        for index, text in enumerate(chunks):
            store.upsert_node(
                Node(
                    id=f"chk:pdf/{paper}:{index:04d}",
                    kind=NodeKind.chunk,
                    title="BERT",  # a title is not the text
                    text=text,
                    metadata={"source_id": f"src:pdf/{paper}", "chunk_index": index},
                )
            )

    found = {
        name: store.is_introduced(name)
        for name in ("MoMa-LLM", "moma-llm", "RobLM", "SayPlan", "GPT-4", "BERT")
    }
    assert found == {
        "MoMa-LLM": True,  # one mention ends a sentence and one has 's
        "moma-llm": True,
        "RobLM": True,
        "SayPlan": False,  # 14 mentions, none in the opening
        "GPT-4": False,
        "BERT": False,
    }
    for odd in ('a"b', "NOT (", "zz*", "text:zz", "-", ""):  # never an FTS syntax error
        assert store.is_introduced(odd) is False


def test_count_sources_mentioning_counts_papers_not_chunks_up_to_a_cap(tmp_path) -> None:
    # Step 38a: a word many papers use is a term (LiDAR), not the short name of one paper.
    store = GraphStore(tmp_path / "graph.sqlite3")
    for name, texts in {
        "A": ["uses LiDAR", "LiDAR again"],
        "B": ["LiDAR maps"],
        "C": ["none"],
    }.items():
        source_id = make_source_id("pdf", name)
        store.upsert_node(Node(id=source_id, kind=NodeKind.paper, title=f"{name} LiDAR"))
        for i, text in enumerate(texts):
            store.upsert_node(
                Node(
                    id=make_chunk_id(source_id, i),
                    kind=NodeKind.chunk,
                    title=name,
                    text=text,
                    metadata={"source_id": source_id},
                )
            )

    assert store.count_sources_mentioning("LiDAR", cap=10) == 2  # titles do not count
    assert store.count_sources_mentioning("lidar", cap=1) == 1  # stops at the cap
    assert store.count_sources_mentioning("AutoBag", cap=10) == 0
    assert store.count_sources_mentioning('Auto"Bag', cap=10) == 0  # never an FTS syntax error


class _TracingStore(GraphStore):
    """Records every SQL statement the store runs."""

    statements: list[str] = []

    def connect(self):
        connection = super().connect()
        connection.set_trace_callback(type(self).statements.append)
        return connection


def test_opening_a_healthy_store_does_not_rebuild_the_search_index(tmp_path) -> None:
    # Every open rebuilt the whole FTS index: 6.8 s at 2,492 papers, paid by the server start and by
    # every rca-ingest or rca-query process (step 30).
    path = tmp_path / "graph.sqlite3"
    GraphStore(path).upsert_node(
        Node(id="src:pdf/a", kind=NodeKind.paper, title="Suction grippers", text="Vacuum cups.")
    )
    _TracingStore.statements = []

    store = _TracingStore(path)

    assert not [sql for sql in _TracingStore.statements if "rebuild" in sql]
    assert [node.id for node in store.search_nodes("vacuum")] == ["src:pdf/a"]


def test_a_node_added_while_the_index_is_checked_is_no_damage(tmp_path) -> None:
    store = GraphStore(tmp_path / "graph.sqlite3")
    nodes = iter(Node(id=f"src:pdf/{i:03}", kind=NodeKind.paper, title="t") for i in range(9))

    def add(_statement: str) -> None:  # what another process does, before each statement
        store.upsert_node(next(nodes))

    with store.connect() as connection:
        connection.set_trace_callback(add)
        is_complete = store._fts_index_complete(connection)
        connection.set_trace_callback(None)
    assert store.get_node("src:pdf/000")
    assert is_complete


def test_a_store_from_before_full_text_search_is_indexed_when_opened(tmp_path) -> None:
    import sqlite3

    path = tmp_path / "graph.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE nodes (id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,"
            " text TEXT, metadata TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO nodes VALUES ('src:pdf/old', 'paper', 'Old paper', 'Conveyor belts.',"
            " '{}', '2026-01-01T00:00:00+00:00')"
        )

    store = GraphStore(path)

    assert [node.id for node in store.search_nodes("conveyor")] == ["src:pdf/old"]


def test_a_missing_search_trigger_is_restored_and_the_index_caught_up(tmp_path) -> None:
    path = tmp_path / "graph.sqlite3"
    store = GraphStore(path)
    with store.connect() as connection:
        connection.execute("DROP TRIGGER nodes_ai")
    store.upsert_node(Node(id="src:pdf/b", kind=NodeKind.paper, title="Bins", text="Packing items"))

    reopened = GraphStore(path)
    reopened.upsert_node(
        Node(id="src:pdf/c", kind=NodeKind.paper, title="Cups", text="Packing items")
    )

    assert sorted(node.id for node in reopened.search_nodes("packing")) == [
        "src:pdf/b",
        "src:pdf/c",
    ]


def test_a_store_restored_from_a_dump_finds_the_right_nodes(tmp_path) -> None:
    # `sqlite3 old .dump | sqlite3 new` writes nodes without their rowids, so the restore numbers
    # them 1..N while the index rows keep the old rowids; the counts still match (step 30 review).
    # This builds that end state directly, as the sqlite3 CLI is not on every CI machine.
    path = tmp_path / "graph.sqlite3"
    store = GraphStore(path)
    for node_id, text in [
        ("src:pdf/a", "Apples"),
        ("src:pdf/b", "Bananas"),
        ("src:pdf/c", "Cherries"),
    ]:
        store.upsert_node(Node(id=node_id, kind=NodeKind.paper, title=node_id, text=text))
    with store.connect() as connection:
        connection.execute("DELETE FROM nodes WHERE id = 'src:pdf/a'")  # rowid 1 becomes a gap
        connection.executescript(
            "DROP TRIGGER nodes_ai; DROP TRIGGER nodes_ad; DROP TRIGGER nodes_au;"
            " UPDATE nodes SET rowid = rowid - 1;"
        )
        connection.executescript(store.schema_path.read_text(encoding="utf-8"))  # triggers back

    reopened = GraphStore(path)

    assert [node.id for node in reopened.search_nodes("cherries")] == ["src:pdf/c"]
    assert [node.id for node in reopened.search_nodes("bananas")] == ["src:pdf/b"]


def test_graph_store_finds_a_short_identifier(tmp_path) -> None:
    # Step 35: terms under 3 characters were dropped, so "V4" alone found nothing.
    store = GraphStore(tmp_path / "graph.sqlite3")
    store.upsert_node(
        Node(id="chk:pdf/dense:0044", kind=NodeKind.chunk, title="Dense #45", text="V4: both")
    )
    store.upsert_node(
        Node(id="chk:pdf/dense:0001", kind=NodeKind.chunk, title="Dense #2", text="unrelated")
    )

    assert [node.id for node in store.search_nodes("What is V4?")] == ["chk:pdf/dense:0044"]


def test_graph_store_finds_an_identifier_written_with_a_suffix(tmp_path) -> None:
    # The index keeps "._-+" inside tokens, so "V4+DMA" and a sentence-final "V4." are tokens of
    # their own; the phrase "v4" alone found neither.
    store = GraphStore(tmp_path / "graph.sqlite3")
    store.upsert_node(
        Node(id="chk:pdf/p:0001", kind=NodeKind.chunk, title="P #2", text="V4+DMA: model")
    )
    store.upsert_node(
        Node(id="chk:pdf/p:0002", kind=NodeKind.chunk, title="P #3", text="We use V4.")
    )
    store.upsert_node(
        Node(id="chk:pdf/p:0003", kind=NodeKind.chunk, title="P #4", text="see Table 3.")
    )

    assert {n.id for n in store.search_nodes("What is V4?")} == {"chk:pdf/p:0001", "chk:pdf/p:0002"}
    assert [n.id for n in store.search_nodes("What does Table 3 show?")] == ["chk:pdf/p:0003"]


def test_graph_store_searches_inside_one_source(tmp_path) -> None:
    # Step 45: a named paper's last slot goes to its passage that holds the question's names.
    store = GraphStore(tmp_path / "graph.sqlite3")
    store.upsert_node(Node(id="src:pdf/p", kind=NodeKind.paper, title="P", text="PSNR of ModelA"))
    for node_id, text in [
        ("chk:pdf/p:0001", "PSNR is a measure of image quality used in many papers"),
        ("chk:pdf/p:0002", "ModelA 21.1 0.81 PSNR SSIM"),
        ("chk:pdf/p:0003", "nothing here"),
        ("chk:pdf/p-2:0001", "ModelA PSNR"),
        ("chk:pdf/pa:0001", "ModelA PSNR"),
        ("chk:pdf/p/x:0001", "ModelA PSNR"),
        ("chk:pdf/a:0001", "ModelA PSNR"),
    ]:
        store.upsert_node(Node(id=node_id, kind=NodeKind.chunk, title="T", text=text))

    question = "What is the PSNR of ModelA?"
    found = store.search_nodes(question, within=["src:pdf/p"])
    assert [node.id for node in found] == ["chk:pdf/p:0002", "chk:pdf/p:0001"]
    assert [n.id for n in store.search_nodes(question, limit=1, within=["src:pdf/p"])] == [
        "chk:pdf/p:0002"
    ]
    assert store.search_nodes(question, within=["src:pdf/missing"]) == []
    # Several sources (step 64), and none.
    two = store.search_nodes(question, within=["src:pdf/pa", "src:pdf/p/x"])
    assert {node.id for node in two} == {"chk:pdf/pa:0001", "chk:pdf/p/x:0001"}
    assert store.search_nodes(question, within=[]) == []


def test_a_query_of_short_quoted_words_searches_without_an_error(tmp_path) -> None:
    # No term is left of it, so the text itself was searched, and its quote ended the phrase:
    # what remains of 'In the paper "<title>": "is"?' once the name is taken out.
    store = GraphStore(tmp_path / "graph.sqlite3")
    store.upsert_node(Node(id="chk:pdf/p:0001", kind=NodeKind.chunk, title="T", text="it is so"))

    for query in ('"is"', '"', 'In : "is"?', "*", "(is", "is\x00", "\x00"):
        store.search_nodes(query)
        store.search_nodes(query, within=["src:pdf/p"])
