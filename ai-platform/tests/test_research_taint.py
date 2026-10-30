"""Static taint analysis tests (JS/TS + Python)."""
from app.research.taint import analyze_js, analyze_python, analyze_source


def _cwes(result):
    return {f["cwe"] for f in result["flows"]}


def test_js_sql_concatenation_flow():
    code = """
    app.get('/user', (req, res) => {
      const id = req.query.id;
      db.query("SELECT * FROM users WHERE id=" + id);
    });
    """
    r = analyze_js(code)
    assert r["summary"]["flows"] >= 1
    assert "CWE-89" in _cwes(r)
    assert any(f["sink"] == "db.query" and not f["sanitized"] for f in r["flows"])


def test_js_parameterised_query_is_safe():
    code = """
    app.get('/user', (req, res) => {
      const id = req.query.id;
      db.query("SELECT * FROM users WHERE id = ?", [id]);
    });
    """
    assert analyze_js(code)["summary"]["flows"] == 0


def test_js_sanitizer_downgrades_not_drops():
    code = """
    app.get('/user', (req, res) => {
      const id = parseInt(req.query.id);
      db.query("SELECT * FROM users WHERE id=" + id);
    });
    """
    r = analyze_js(code)
    assert r["summary"]["flows"] >= 1
    assert r["flows"][0]["sanitized"] is True


def test_js_command_injection():
    code = "const host = req.query.host; child_process.exec('ping -c1 ' + host);"
    r = analyze_js(code)
    assert "CWE-78" in _cwes(r)


def test_js_path_traversal():
    code = "const f = req.query.file; fs.readFile('/data/' + f, cb);"
    r = analyze_js(code)
    assert "CWE-22" in _cwes(r)


def test_js_template_string_propagation():
    code = """
    app.post('/run', (req, res) => {
      let cmd = 'echo ';
      cmd += req.body.name;
      child_process.exec(cmd);
    });
    """
    assert "CWE-78" in _cwes(analyze_js(code))


def test_python_fstring_sqli():
    code = '''
def handler(request):
    uid = request.args.get("id")
    return db.execute(f"SELECT * FROM u WHERE id={uid}")
'''
    r = analyze_python(code)
    assert "CWE-89" in _cwes(r)
    assert r["flows"][0]["line"] == 4


def test_python_parameterised_safe():
    code = '''
def handler(request):
    uid = request.args.get("id")
    return db.execute("SELECT * FROM u WHERE id = %s", (uid,))
'''
    assert analyze_python(code)["summary"]["flows"] == 0


def test_python_int_sanitizer():
    code = '''
def handler(request):
    uid = int(request.args.get("id"))
    return db.execute("SELECT * FROM u WHERE id=" + str(uid))
'''
    r = analyze_python(code)
    # sanitized flows are surfaced, not silently dropped
    assert r["summary"]["flows"] >= 1
    assert r["flows"][0]["sanitized"] is True


def test_python_command_injection_shell_true():
    code = '''
def handler(request):
    name = request.form["name"]
    subprocess.run("ping " + name, shell=True)
'''
    r = analyze_python(code)
    assert "CWE-78" in _cwes(r)


def test_python_subprocess_list_form_not_flagged():
    code = '''
def handler(request):
    name = request.form["name"]
    subprocess.run(["ping", name])
'''
    assert analyze_python(code)["summary"]["flows"] == 0


def test_python_yaml_unsafe_load():
    code = '''
def handler(request):
    data = request.data
    return yaml.load(data)
'''
    assert "CWE-502" in _cwes(analyze_python(code))


def test_auto_language_detection():
    js = analyze_source("const x = req.query.id; db.query('select ' + x)")
    py = analyze_source("def f(request):\n    x = request.args['id']\n    os.system(x)\n")
    assert js["language"] == "javascript"
    assert py["language"] == "python"


def test_syntax_error_is_reported_not_raised():
    r = analyze_python("def broken(:\n  pass")
    assert r["summary"]["flows"] == 0
    assert "SyntaxError" in r.get("error", "")
