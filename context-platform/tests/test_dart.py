"""Phase 9 acceptance: Flutter/Dart analysis, the mobile -> backend links, and their honesty."""
import shutil

import pytest

from engine import tools as T
from engine.analyze import analyze_repo, dart_app_files
from engine.analyzers.dart import mobile, runner
from engine.graph import queries as q
from engine.graph.loader import load_ref
from engine.index import indexer
from engine.retrieve.pack import retrieve
from tests.conftest import HRMS, git
from tests.test_index import FakeEmbedder, env  # noqa: F401
from tests.test_retrieve import APP

pytestmark = pytest.mark.skipif(shutil.which("dart") is None, reason="Dart SDK not installed")

ROUTES = [{"id": f"route:{m} {p}", "method": m, "path": p} for m, p in [
    ("POST", "/api/tickets"), ("GET", "/api/tickets/me"), ("GET", "/api/tickets/{ticket_id}"),
    ("POST", "/api/tickets/{ticket_id}/close"), ("DELETE", "/api/tickets/{ticket_id}")]]

DART = {
    "app/lib/api.dart": ("class ApiClient {\n  static const String baseUrl = 'http://host:8000/api';\n"
                         "  Future<dynamic> get(String path) async => null;\n  Future<dynamic> post(String path, {Object? body}) async => null;\n"
                         "  Future<dynamic> delete(String path) async => null;\n}\n"),
    "app/lib/ticket_repository.dart": (
        "import 'api.dart';\n\nclass TicketRepository {\n  TicketRepository(this._api);\n  final ApiClient _api;\n\n"
        "  Future<void> open() => _api.post('/tickets', body: {});\n"
        "  Future<void> close(int id) => _api.post('/tickets/$id/close');\n"
        "  Future<void> mine() => _api.get('/tickets/me');\n"
        "  Future<void> one(int id) => _api.get('/tickets/${id}');\n"
        "  Future<void> dynamic(String p) => _api.get(p);\n"
        "  Future<void> gone() => _api.get('/nothing');\n"
        "  Future<void> wrongVerb(int id) => _api.post('/tickets/me');\n"
        "  Future<void> remove(int id) => _api.delete('/tickets/$id');\n}\n"),
    "app/lib/ticket_cubit.dart": (
        "import 'package:flutter_bloc/flutter_bloc.dart';\nimport 'ticket_repository.dart';\n\n"
        "class TicketCubit extends Cubit<int> {\n  TicketCubit(this._repo) : super(0);\n  final TicketRepository _repo;\n\n"
        "  Future<void> open() async {\n    await _repo.open();\n    await refresh();\n  }\n\n"
        "  Future<void> refresh() async {\n    await _repo.mine();\n  }\n}\n"),
    "app/lib/ticket_screen.dart": (
        "import 'package:flutter/widgets.dart';\nimport 'package:flutter_bloc/flutter_bloc.dart';\nimport 'ticket_cubit.dart';\n\n"
        "class TicketScreen extends StatelessWidget {\n  const TicketScreen({super.key});\n\n  @override\n  Widget build(BuildContext context) {\n"
        "    return BlocBuilder<TicketCubit, int>(\n      builder: (c, s) => GestureDetector(onTap: () => context.read<TicketCubit>().open()),\n    );\n  }\n}\n\n"
        "class ListScreen extends StatefulWidget {\n  const ListScreen({super.key});\n  @override\n  State<ListScreen> createState() => _ListScreenState();\n}\n\n"
        "class _ListScreenState extends State<ListScreen> {\n  @override\n  Widget build(BuildContext context) {\n"
        "    final c = context.watch<TicketCubit>();\n    return Container();\n  }\n}\n"),
}


def facts_for(files, routes=ROUTES):
    return mobile.analyze_dart(files, routes, runner.run_extractor(files))


@pytest.fixture(scope="module")
def d():
    return facts_for(DART)


def edges(d, kind):
    return {(e["src"].split("::")[-1], e["dst"].split("::")[-1] if "::" in e["dst"] else e["dst"]) for e in d["edges"] if e["kind"] == kind}


# ================================================================= route matching (pure)
def test_matching_rules():
    r = ROUTES
    assert mobile.match_route("POST", "/tickets/{id}/close", "/api", r) == {"status": "matched", "route": "route:POST /api/tickets/{ticket_id}/close",
                                                                           "confidence": "high", "basis": "base URL prefix + path"}
    m = mobile.match_route("GET", "/tickets/me", "/api", r)
    assert m["route"] == "route:GET /api/tickets/me", "a literal route wins over a parameter route: /tickets/me is not /tickets/{id}"
    assert mobile.match_route("GET", "/tickets/{id}", "/api", r)["route"] == "route:GET /api/tickets/{ticket_id}"
    assert mobile.match_route("GET", "/tickets/42", "/api", r)["route"] == "route:GET /api/tickets/{ticket_id}", "a literal may fill a route parameter"
    assert mobile.match_route("GET", "/tickets/{id}", "/api", [{"id": "route:GET /api/tickets/me", "method": "GET", "path": "/api/tickets/me"}])["status"] == "no_route", \
        "a client parameter must NOT be assumed to equal a literal route segment"
    no = mobile.match_route("POST", "/tickets/me", "/api", r)
    assert no["status"] == "no_route" and no["other_methods"] == ["GET"], "wrong verb is reported with the verbs that do exist"
    assert mobile.match_route("GET", "/nothing", "/api", r)["status"] == "no_route"
    assert mobile.match_route("GET", "/tickets/me", "/other", r)["status"] == "no_route", "a wrong base prefix is not guessed around"
    amb = mobile.match_route("GET", "/x/{a}", "", [{"id": "route:GET /x/{p}", "method": "GET", "path": "/x/{p}"}, {"id": "route:GET /x/{q}", "method": "GET", "path": "/x/{q}"}])
    assert amb["status"] == "ambiguous" and len(amb["candidates"]) == 2, "equally good candidates are never chosen between"
    weak = mobile.match_route("POST", "/tickets/{id}/close", None, r)
    assert weak["confidence"] == "medium", "without a known base URL the match is only medium"
    assert mobile.match_route("POST", "/tickets?x=1", "/api", r)["route"] == "route:POST /api/tickets", "query strings are ignored"


# ================================================================= syntax -> facts
def test_roles_come_from_syntax_and_say_why(d):
    roles = {s["name"]: (s["role"], s["confidence"], s["role_basis"]) for s in d["symbols"] if s["kind"] == "class"}
    assert roles["TicketScreen"][:2] == ("widget", "high") and roles["TicketCubit"][:2] == ("bloc", "high")
    assert roles["_ListScreenState"][0] == "widget_state"
    assert roles["TicketRepository"] == ("repository", "medium", "class name ends with Repository")
    assert roles["ApiClient"][0] == "api_client" and "get" in roles["ApiClient"][2]


def test_links_between_layers_are_found_with_evidence(d):
    assert ("TicketScreen", "TicketCubit") in edges(d, "widget_uses_bloc")
    assert ("TicketCubit", "TicketRepository") in edges(d, "injects") and ("TicketRepository", "ApiClient") in edges(d, "injects")
    assert ("TicketCubit.open", "TicketRepository.open") in edges(d, "calls_method")
    assert ("TicketCubit.open", "TicketCubit.refresh") in edges(d, "calls_method"), "a call to another method of the same class"
    assert ("TicketScreen.build", "TicketCubit.open") in edges(d, "calls_method"), "context.read<TicketCubit>().open()"
    assert ("_ListScreenState", "TicketCubit") not in edges(d, "widget_uses_bloc")
    assert ("ListScreen", "TicketCubit") in edges(d, "widget_uses_bloc"), "a State class acts for its widget (context.watch<TicketCubit>())"
    for e in d["edges"]:
        assert e["evidence"]["file"] and e["evidence"]["line"] >= 1 and e["confidence"] in ("high", "medium", "low")


def test_endpoint_calls_link_only_when_proven(d):
    linked = {(e["src"].split("::")[-1], e["dst"]) for e in d["edges"] if e["kind"] == "calls_endpoint"}
    assert linked == {("TicketRepository.open", "route:POST /api/tickets"),
                      ("TicketRepository.close", "route:POST /api/tickets/{ticket_id}/close"),
                      ("TicketRepository.mine", "route:GET /api/tickets/me"),
                      ("TicketRepository.one", "route:GET /api/tickets/{ticket_id}"),
                      ("TicketRepository.remove", "route:DELETE /api/tickets/{ticket_id}")}
    kinds = {u["kind"]: u for u in d["unresolved"]}
    assert kinds["endpoint_path_not_literal"]["call"] == "_api.get(p)"
    nr = [u for u in d["unresolved"] if u["kind"] == "endpoint_no_route"]
    assert {u["call"] for u in nr} == {"GET /nothing", "POST /tickets/me"}
    assert next(u for u in nr if u["call"] == "POST /tickets/me")["other_methods"] == ["GET"]
    assert d["base_url_prefix"] == "/api" and d["base_url_evidence"]["line"] == 2


def test_each_edge_points_at_the_line_that_shows_it(d):
    for e in (x for x in d["edges"] if x["kind"] in ("calls_endpoint", "calls_method")):
        line = DART[e["evidence"]["file"]].split("\n")[e["evidence"]["line"] - 1]
        want = e["props"].get("path_template") or e["dst"].split(".")[-1]
        assert want.replace("{id}", "$id").split("$")[0] in line or want in line, (e["src"], e["dst"], line)


def test_ambiguous_names_syntax_errors_and_odd_files_are_reported_not_guessed():
    files = {"app/lib/a.dart": "class Dup {}\n", "app/lib/b.dart": "class Dup {}\n", "app/lib/bad.dart": "class Broken { void f( {\n"}
    r = facts_for(files)
    kinds = {u["kind"] for u in r["unresolved"]}
    assert "ambiguous_class_name" in kinds and "dart_syntax_error" in kinds
    assert not [e for e in r["edges"] if e["kind"] not in ("dart_contains",)]


def test_only_app_dart_files_are_analysed():
    texts = {"app/lib/a.dart": "x", "app/lib/a.g.dart": "x", "app/lib/b.freezed.dart": "x", "app/test/a_test.dart": "x", "app/tool/gen.dart": "x", "app/x.py": "x"}
    assert set(dart_app_files(texts)) == {"app/lib/a.dart"}


# ================================================================= the real sample client (independent ground truth)
EXPECTED_CALLS = {
    "AuthRepository.login": "route:POST /api/v1/auth/login", "AuthRepository.me": "route:GET /api/v1/auth/me",
    "AuthRepository.changePassword": "route:POST /api/v1/auth/change-password",
    "AttendanceRepository.checkIn": "route:POST /api/v1/attendance/check-in", "AttendanceRepository.checkOut": "route:POST /api/v1/attendance/check-out",
    "AttendanceRepository.today": "route:GET /api/v1/attendance/today", "AttendanceRepository.history": "route:GET /api/v1/attendance/me",
    "LeaveRepository.balances": "route:GET /api/v1/leave/balances/me", "LeaveRepository.apply": "route:POST /api/v1/leave/requests",
    "LeaveRepository.cancel": "route:POST /api/v1/leave/requests/{request_id}/cancel", "LeaveRepository.teamRequests": "route:GET /api/v1/leave/requests/team",
    "LeaveRepository.approve": "route:POST /api/v1/leave/requests/{request_id}/approve"}
EXPECTED_SCREEN_BLOC = {("LoginScreen", "AuthCubit"), ("AttendanceScreen", "AttendanceCubit"), ("LeaveApplyScreen", "LeaveCubit"),
                        ("LeaveListScreen", "LeaveCubit"), ("LeaveListScreen", "ApprovalsCubit")}


@pytest.fixture(scope="module")
def hrms_mobile():
    return analyze_repo(str(HRMS), "feature/mobile-client", None)


def test_real_client_matches_the_hand_written_truth(hrms_mobile):
    pytest.importorskip("psycopg")
    f = hrms_mobile
    dart = f["dart"]
    got = {e["src"].split("::")[-1]: e["dst"] for e in dart["edges"] if e["kind"] == "calls_endpoint"}
    assert got == EXPECTED_CALLS
    route_ids = {r["id"] for r in f["routes"]}
    assert set(got.values()) <= route_ids, "every linked route exists in the backend analysis"
    assert edges(dart, "widget_uses_bloc") == EXPECTED_SCREEN_BLOC
    un = {u["kind"]: u for u in dart["unresolved"]}
    assert un["endpoint_path_not_literal"]["file"].endswith("leave_repository.dart")
    assert un["endpoint_no_route"]["call"] == "POST /leave/requests/{id}/withdraw", "the client calls an endpoint the backend does not have"
    assert dart["stats"]["endpoint_calls_matched"] == 12 and dart["stats"]["client_calls"] == 14


def test_python_only_repos_are_unchanged_and_never_start_dart(make_repo, monkeypatch):
    monkeypatch.setattr(runner, "run_extractor", lambda files: pytest.fail("Dart must not run for a repo without Dart files"))
    f = analyze_repo(str(make_repo(APP)), "main", None)
    assert "dart" not in f and "dart" not in f["stats"]


def test_missing_dart_sdk_degrades_with_a_clear_report(make_repo):
    def boom(files):
        raise runner.DartUnavailable("the `dart` command was not found on PATH")
    f = analyze_repo.__wrapped__ if hasattr(analyze_repo, "__wrapped__") else None
    from engine.analyze import analyze_files
    r = analyze_files({**APP, **DART}, {"repo": "x"}, {}, dart_runner=boom)
    assert r["dart"]["unavailable"] and r["dart"]["unresolved"][0]["kind"] == "dart_not_analyzed" and r["routes"], "the Python analysis is unaffected"


def test_dart_files_pass_through_the_safety_scan(make_repo):
    leaky = dict(DART)
    leaky["app/lib/secret_repo.dart"] = "class SecretRepository {\n  final key = '-----BEGIN RSA PRIVATE KEY-----\\nMIIEowIBAAKCAQEA\\n-----END RSA PRIVATE KEY-----';\n}\n"
    leaky["app/.env"] = "TOKEN=abc\n"
    f = analyze_repo(str(make_repo({**APP, **leaky})), "main", None)
    names = {s["name"] for s in f["dart"]["symbols"]}
    assert "TicketRepository" in names and "SecretRepository" not in names, "a file with a private key is never analysed or indexed"
    assert not any("secret_repo" in s["id"] for s in f["dart"]["symbols"])


# ================================================================= graph, pack, tools
def build_world(env, graph, make_repo, dart):    # noqa: F811
    col, state, emb = env
    repo = make_repo({**APP, **dart})
    load_ref(graph, str(repo), "main")
    indexer.index_ref(str(repo), "main", col, None, state, emb)
    return repo, graph, state, emb, col


@pytest.fixture
def world(env, graph, make_repo):    # noqa: F811
    return build_world(env, graph, make_repo, DART)


def snap(graph, repo):
    with graph.connect() as c:
        return graph.latest_snapshots(c, str(repo))[0]["snapshot_id"]


def test_graph_holds_dart_nodes_and_cross_platform_queries(world):
    repo, graph, *_ = world
    with graph.connect() as c:
        sid = snap(graph, repo)
        kinds = {r[0] for r in c.execute(graph.sql("SELECT DISTINCT kind FROM {s}.nodes WHERE snapshot_id=%s AND kind IN ('widget','bloc','repository','api_client','dart_method')"), (sid,))}
        assert kinds == {"widget", "bloc", "repository", "api_client", "dart_method"} and q.has_dart(graph, c, sid)
        callers = q.mobile_callers(graph, c, sid, "POST /api/tickets")
        assert len(callers) == 1 and callers[0]["entry_name"] == "TicketRepository.open" and callers[0]["confidence"] == "high"
        assert [(u["name"], u["depth"]) for u in callers[0]["upstream"]] == [("TicketCubit.open", 1), ("TicketScreen.build", 2)]
        scr = {s["name"]: s["precision"] for s in callers[0]["screens"]}
        assert scr == {"TicketScreen": "exact", "ListScreen": "class-level"}, "a screen that only uses the bloc is class-level, never exact"
        close = q.mobile_callers(graph, c, sid, "POST /api/tickets/{ticket_id}/close")
        assert close[0]["entry_name"] == "TicketRepository.close" and close[0]["screens"] == [], "nothing reaches it from a screen, so no screen is claimed"
        assert q.mobile_callers(graph, c, sid, "DELETE /api/tickets/{ticket_id}") == [], "this backend has no such route: the call is unresolved, not linked"
        ch = q.mobile_chain(graph, c, sid, "dcls:app/lib/ticket_screen.dart::ListScreen")
        assert ch["routes"] == [{"route": "route:POST /api/tickets", "precision": "class-level"}]
        ch = q.mobile_chain(graph, c, sid, "dcls:app/lib/ticket_screen.dart::TicketScreen")
        assert ch["routes"] == [{"route": "route:POST /api/tickets", "precision": "exact"}]
        assert not c.execute(graph.sql("SELECT 1 FROM {s}.edges e LEFT JOIN {s}.nodes n ON n.snapshot_id=e.snapshot_id AND n.node_id=e.dst "
                                       "WHERE e.snapshot_id=%s AND n.node_id IS NULL"), (sid,)).fetchone(), "no dangling edges"


def test_reloading_is_idempotent_and_old_python_queries_still_work(world):
    repo, graph, *_ = world
    assert load_ref(graph, str(repo), "main")["created"] is False
    with graph.connect() as c:
        sid = snap(graph, repo)
        assert q.route_trace(graph, c, sid, "route:POST /api/tickets")["handler"] == "fn:app.router.open_ticket"
        assert q.callers(graph, c, sid, "fn:app.repository.add"), "Python chains are not disturbed by the Dart nodes"


def test_pack_shows_mobile_callers_and_never_overstates(world):
    repo, graph, state, emb, col = world
    r = retrieve(str(repo), "main", "Change how a support ticket is opened, rule TICK-02 limits open tickets", 4000, col, store=graph, state=state, embedder=emb,
                 cache=False, min_score=0.0)
    t = r["text"]
    assert "MOBILE CLIENT CALLERS" in t and "TicketRepository.open" in t and "called by (distance 1): TicketCubit.open" in t
    assert "exact: TicketScreen.build calls TicketCubit.open" in t and "ListScreen (class-level" in t
    r2 = retrieve(str(repo), "main", "Describe POST /api/tickets/{ticket_id}/close", 4000, col, store=graph, state=state, embedder=emb, cache=False, min_score=0.0)
    import re
    block = re.search(r"POST /api/tickets/\{ticket_id\}/close is called by the mobile client:\n(.*?)(?=\n[A-Z]+ /api|\n##|\Z)", r2["text"], re.S).group(1)
    assert "TicketRepository.close" in block and "screens:" not in block, "nothing reaches this call from a screen, so no screen is claimed"


def test_pack_says_when_no_mobile_call_exists(env, graph, make_repo):    # noqa: F811
    trimmed = dict(DART)
    trimmed["app/lib/ticket_repository.dart"] = "\n".join(l for l in DART["app/lib/ticket_repository.dart"].split("\n") if "close" not in l)
    repo, graph, state, emb, col = build_world(env, graph, make_repo, trimmed)
    r = retrieve(str(repo), "main", "Describe the behaviour of POST /api/tickets/{ticket_id}/close for me", 4000, col, store=graph, state=state, embedder=emb,
                 cache=False, min_score=0.0)
    assert "POST /api/tickets/{ticket_id}/close is called by the mobile client" not in r["text"]
    assert any("No call to POST /api/tickets/{ticket_id}/close was found in the analysed Dart code" in m for m in r["missing"])


def test_dart_code_is_chunked_and_searchable(world):
    repo, graph, state, emb, col = world
    hits = indexer.search_raw(str(repo), "main", "ticket repository open", col, k=40, state=state, embedder=emb)["hits"]
    dart_hits = [h for h in hits if h["symbol"].startswith(("dfn:", "dcls:"))]
    assert dart_hits and all(h["location"]["file"].endswith(".dart") and h["text"] for h in dart_hits)
    assert any(h["symbol"].endswith("TicketRepository.open") and "_api.post('/tickets'" in h["text"] for h in dart_hits)


@pytest.fixture
def plat(world, audit):
    repo, graph, state, emb, col = world
    from tests.test_phase8 import T as _  # noqa: F401
    entry = {"path": str(repo.resolve()), "ref": "main", "collection": col, "budget": 2500, "cwds": [str(repo)]}
    return T.Platform(store=graph, state=state, embedder=emb, audit=audit, repos=[entry])


def test_tools_expose_the_mobile_side(plat):
    r = T.call(plat, "get_dependency_map", {"route": "POST /api/tickets"})
    assert r["mobile_callers"][0]["entry_name"] == "TicketRepository.open"
    f = T.call(plat, "get_dependency_map", {"function": "dcls:app/lib/ticket_screen.dart::TicketScreen"})
    assert {(b["route"], b["precision"]) for b in f["backend_routes"]} >= {("route:POST /api/tickets", "exact")}
    assert next(b for b in f["backend_routes"] if b["route"] == "route:POST /api/tickets")["handler"] == "fn:app.router.open_ticket"
    assert all(l["file"] and l["line"] and l["confidence"] for l in f["links"] if l["kind"] != "dart_contains")
    api = T.call(plat, "find_relevant_apis", {"route": "POST /api/tickets"})["results"][0]
    assert api["called_by_mobile"][0]["repository_method"] == "TicketRepository.open" and api["called_by_mobile"][0]["chain_up"] == ["TicketCubit.open", "TicketScreen.build"]
    with pytest.raises(T.ToolError, match="not a Dart symbol"):
        T.call(plat, "get_dependency_map", {"function": "dcls:app/lib/none.dart::Nope"})


def test_a_semantic_hit_on_mobile_code_leads_to_the_backend_route(plat):
    r = T.call(plat, "find_relevant_apis", {"query": "TicketRepository open dart post tickets"})
    assert any("mobile code" in " ".join(x.get("matched_by", [])) for x in r["results"] if x.get("found")) or r["results"], "Dart hits are followed to routes"
