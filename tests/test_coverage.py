"""
Characterization tests that close the coverage gaps (issue #28).

They pin what the package does today, including where it may look wrong, so that
moving this code, or switching another project over to it, fails a test instead of
changing behavior. tests/conftest.py puts the local src first on sys.path.
"""

import importlib.util
import io
import os.path
import runpy
import sys

import example_paths as paths
import lxml.etree  # pylint: disable=import-error
import pytest
from test_regression import run_cli

import validate_bes_xml  # pylint: disable=import-error

vbx = validate_bes_xml.validate_bes_xml
Status = validate_bes_xml.Status

MODULE_FILE = vbx.__file__
BOM = b"\xef\xbb\xbf"


def schema_name(result):
    """Return the file name of the schema a result used, or None."""
    return None if result.schema is None else os.path.basename(result.schema)


def read_bytes(file_path):
    """Return the bytes of a file."""
    with open(file_path, "rb") as file:
        return file.read()


def write_bytes(file_path, data):
    """Write bytes to a file and return its path as a str."""
    with open(file_path, "wb") as file:
        file.write(data)
    return str(file_path)


def to_crlf(data):
    """Return bytes with every line ending as CRLF."""
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


# ---------------------------------------------------------------------------
# every bundled schema: one valid and one invalid document
# ---------------------------------------------------------------------------


def example(folder, name):
    """Return validate_bes() kwargs for an example file."""
    return {"path": os.path.join(folder, name)}


GOOD, BAD = paths.GOOD_EXAMPLES_DIR, paths.BAD_EXAMPLES_DIR

# schema -> (kwargs for a valid document, kwargs for a schema-invalid document,
#            a substring of the invalid document's first error message)
SCHEMA_CASES = {
    "BES.xsd": (
        {"path": paths.GOOD_BES},
        {"path": paths.BAD_BES},
        "Missing child element(s)",
    ),
    "BESOJO.xsd": (
        {"path": paths.GOOD_OJO},
        {"xml": "<BES><Bogus/></BES>", "filename": "bad.ojo"},
        "Element 'Bogus'",
    ),
    "BESAPI.xsd": (
        {"xml": "<BESAPI/>"},
        {"xml": "<BESAPI><Bogus/></BESAPI>"},
        "Element 'Bogus'",
    ),
    "BESDomain.xsd": (
        {
            "xml": '<Domains><Domain ID="ABCD" Title="Test"/></Domains>',
            "filename": "good.BESDomain",
        },
        {"xml": "<Domains/>", "filename": "bad.BESDomain"},
        "Expected is ( Domain )",
    ),
    "Site.xsd": (
        example(GOOD, "site.xml"),
        example(BAD, "site_two_relevance.xml"),
        "Element 'Relevance'",
    ),
    "SiteConfig.xsd": (
        example(GOOD, "siteConfig.xml"),
        example(BAD, "siteConfig_out_of_order.xml"),
        "Element 'BesFileDir'",
    ),
    "Digest.xsd": (
        example(GOOD, "digest.xml"),
        example(BAD, "digest_out_of_order.xml"),
        "Element 'Relevance'",
    ),
    "SoftwareIdentityCatalog.xsd": (
        example(GOOD, "SoftwareIdentityCatalog.xml"),
        example(BAD, "SoftwareIdentityCatalog_bad_size.xml"),
        "The value '12a'",
    ),
}


def test_schema_cases_cover_every_bundled_schema():
    """A schema added to the package must get a valid and an invalid case here."""
    assert set(SCHEMA_CASES) == paths.BUNDLED_SCHEMAS


@pytest.mark.parametrize("schema", sorted(SCHEMA_CASES))
def test_bundled_schema_accepts_a_valid_document(schema):
    """Each bundled schema is picked for, and passes, a valid document."""
    result = validate_bes_xml.validate_bes(**SCHEMA_CASES[schema][0])
    assert result.status is Status.VALID
    assert result.errors == []
    assert schema_name(result) == schema
    assert result.inferred_schema == schema


@pytest.mark.parametrize("schema", sorted(SCHEMA_CASES))
def test_bundled_schema_rejects_an_invalid_document(schema):
    """Each bundled schema is picked for, and fails, an invalid document."""
    _good, bad, message = SCHEMA_CASES[schema]
    result = validate_bes_xml.validate_bes(**bad)
    assert result.status is Status.INVALID
    assert result.errors
    assert all(isinstance(line, int) for line, _message in result.errors)
    assert message in result.errors[0][1]
    assert schema_name(result) == schema
    assert result.inferred_schema == schema


def test_besdomain_root_without_file_name_has_no_schema():
    """<Domains> is only checked against BESDomain.xsd by the .BESDomain name."""
    result = validate_bes_xml.validate_bes(
        xml='<Domains><Domain ID="ABCD" Title="Test"/></Domains>'
    )
    assert result.status is Status.NO_SCHEMA
    assert result.inferred_schema == "Domains.xsd"


# ---------------------------------------------------------------------------
# UTF-8 BOM and CRLF line endings
# ---------------------------------------------------------------------------


@pytest.fixture(name="bom_crlf_good")
def fixture_bom_crlf_good():
    """The good example .bes with a UTF-8 BOM and CRLF line endings."""
    data = BOM + to_crlf(read_bytes(paths.GOOD_BES))
    assert data.count(b"\r\n") > 1
    return data


@pytest.mark.parametrize(
    "make_kwargs",
    [
        pytest.param(lambda data, path: {"path": path}, id="path"),
        pytest.param(lambda data, path: {"source": path}, id="str-path-guess"),
        pytest.param(lambda data, path: {"xml": data}, id="bytes"),
        pytest.param(lambda data, path: {"xml": data.decode("utf-8")}, id="str"),
        pytest.param(lambda data, path: {"source": io.BytesIO(data)}, id="bytes-io"),
        pytest.param(
            lambda data, path: {"source": io.StringIO(data.decode("utf-8"))},
            id="string-io",
        ),
    ],
)
def test_bom_and_crlf_are_valid_from_every_source(make_kwargs, bom_crlf_good, tmp_path):
    """A BOM and CRLF line endings don't change the result, whatever the source."""
    path = write_bytes(tmp_path / "bom_crlf.bes", bom_crlf_good)
    result = validate_bes_xml.validate_bes(**make_kwargs(bom_crlf_good, path))
    assert result.status is Status.VALID
    assert schema_name(result) == "BES.xsd"


@pytest.mark.parametrize(
    "make_source", [lambda text: text, io.StringIO], ids=["str", "string-io"]
)
def test_text_source_strips_every_leading_bom(make_source):
    """
    Text sources drop all leading BOMs before parsing.

    lxml alone accepts one re-encoded BOM but rejects a second, so this pins the
    lstrip in _parse_text(), not lxml's own BOM handling.
    """
    text = "\ufeff\ufeff<BESAPI/>"
    with pytest.raises(lxml.etree.XMLSyntaxError):
        lxml.etree.fromstring(text.encode("utf-8"))
    result = validate_bes_xml.validate_bes(xml=make_source(text))
    assert result.status is Status.VALID
    assert schema_name(result) == "BESAPI.xsd"


def test_validate_xml_bom_and_crlf_file(bom_crlf_good, tmp_path, capsys):
    """The old validate_xml() API passes such a file and prints nothing."""
    path = write_bytes(tmp_path / "bom_crlf.bes", bom_crlf_good)
    assert vbx.validate_xml(path) is True
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("prefix", [b"", BOM], ids=["no-bom", "bom"])
def test_crlf_error_lines_match_lf_error_lines(prefix, tmp_path):
    """CRLF counts as one line break, so schema error lines match the LF file."""
    lf_data = read_bytes(paths.BAD_BES).replace(b"\r\n", b"\n")
    lf_result = validate_bes_xml.validate_bes(
        path=write_bytes(tmp_path / "lf.bes", lf_data)
    )
    crlf_result = validate_bes_xml.validate_bes(
        path=write_bytes(tmp_path / "crlf.bes", prefix + to_crlf(lf_data))
    )
    assert lf_result.status is Status.INVALID
    assert crlf_result.errors == lf_result.errors


def test_bom_and_crlf_syntax_error_line(tmp_path):
    """A syntax error after a BOM and CRLF lines reports the right line."""
    data = BOM + b'<?xml version="1.0"?>\r\n<BES>\r\n<Task>\r\n</BES>\r\n'
    result = validate_bes_xml.validate_bes(path=write_bytes(tmp_path / "s.bes", data))
    assert result.status is Status.SYNTAX_ERROR
    assert result.errors[0][0] == 4


def test_file_walk_counts_bom_and_crlf_file_as_valid(bom_crlf_good, tmp_path, capsys):
    """The file walk passes a BOM + CRLF file."""
    write_bytes(tmp_path / "bom_crlf.bes", bom_crlf_good)
    assert vbx.validate_all_files(str(tmp_path)) == 0
    assert capsys.readouterr().out == "0 errors found in 1 xml files\n"


# ---------------------------------------------------------------------------
# a schema that fails to compile when it is used
# ---------------------------------------------------------------------------


@pytest.fixture(name="broken_bes_schema")
def fixture_broken_bes_schema(tmp_path):
    """A BES.xsd passed in by the caller that is not a valid schema."""
    schema = write_bytes(tmp_path / "BES.xsd", b"<not-a-schema/>")
    yield schema
    # the compiled-schema cache would otherwise remember this path
    vbx._load_schema.cache_clear()  # pylint: disable=protected-access


def test_schema_that_fails_to_compile_is_an_error(broken_bes_schema):
    """The new API returns ERROR with the schema path and lxml's message."""
    result = validate_bes_xml.validate_bes(
        path=paths.GOOD_BES, schema_pathnames=[broken_bes_schema]
    )
    assert result.status is Status.ERROR
    assert result.valid is False
    assert result.schema == broken_bes_schema
    assert result.inferred_schema == "BES.xsd"
    assert len(result.errors) == 1
    assert result.errors[0][0] is None
    assert result.errors[0][1] == (
        "The XML document '%s' is not a schema document." % broken_bes_schema
    )


def test_validate_xml_schema_that_fails_to_compile_prints_error(
    broken_bes_schema, capsys
):
    """The old API prints lxml's message on one line and returns False."""
    assert vbx.validate_xml(paths.GOOD_BES, [broken_bes_schema]) is False
    assert capsys.readouterr().out == (
        "The XML document '%s' is not a schema document.\n" % broken_bes_schema
    )


def test_validate_xml_schema_that_fails_to_compile_quiet(broken_bes_schema, capsys):
    """With verbose=False, validate_xml() prints nothing."""
    assert vbx.validate_xml(paths.GOOD_BES, [broken_bes_schema], verbose=False) is False
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# validate_xml() with a source that is not a path
# ---------------------------------------------------------------------------


def test_validate_xml_accepts_bytes_content():
    """The old API guesses the type of a non-path source, so bytes work."""
    assert vbx.validate_xml(read_bytes(paths.GOOD_BES), verbose=False) is True


def test_validate_xml_unsupported_type_prints_and_returns_false(capsys):
    """The old API turns the TypeError for an unsupported type into False."""
    assert vbx.validate_xml(42) is False
    assert capsys.readouterr().out == "unsupported XML source type: int\n"


def test_validate_xml_unsupported_type_quiet(capsys):
    """With verbose=False, validate_xml() prints nothing for a bad type either."""
    assert vbx.validate_xml(42, verbose=False) is False
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# the file walk
# ---------------------------------------------------------------------------


@pytest.fixture(name="walk_tree")
def fixture_walk_tree(tmp_path):
    """
    A tree of content files.

    Good: top.bes, nested/deeper/UPPER.BES, nested/w.ojo.
    Bad: nested/broken.bes (syntax), nested/deeper/noschema.bes (no schema).
    Not scanned: notes.xml, .git/hidden.bes.
    """
    good = read_bytes(paths.GOOD_BES)
    deeper = tmp_path / "nested" / "deeper"
    deeper.mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    write_bytes(tmp_path / "top.bes", good)
    write_bytes(deeper / "UPPER.BES", good)
    write_bytes(tmp_path / "nested" / "w.ojo", read_bytes(paths.GOOD_OJO))
    write_bytes(tmp_path / "nested" / "broken.bes", b"<BES>")
    write_bytes(deeper / "noschema.bes", b"<Unknown/>")
    write_bytes(tmp_path / "notes.xml", b"<BES>")
    write_bytes(tmp_path / ".git" / "hidden.bes", b"<BES>")
    return tmp_path


def test_file_walk_counts_nested_and_upper_case_files(walk_tree, capsys):
    """Subfolders are scanned, extensions match in any case, .git is skipped."""
    assert vbx.validate_all_files(str(walk_tree)) == 2
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "2 errors found in 5 xml files"
    assert "broken.bes" in out
    assert "noschema.bes" in out
    assert "hidden.bes" not in out


def test_file_walk_with_xml_extension(walk_tree, capsys):
    """The file_extensions argument picks what is scanned; .git stays skipped."""
    assert vbx.validate_all_files(str(walk_tree), (".xml",)) == 1
    assert capsys.readouterr().out.splitlines()[-1] == "1 errors found in 1 xml files"


def test_file_walk_extensions_argument_is_case_sensitive(walk_tree, capsys):
    """
    Only file names are lowercased, so an upper-case extension matches nothing.

    Pins today's behavior; see the PR for issue #28.
    """
    assert vbx.validate_all_files(str(walk_tree), (".XML", ".BES")) == 0
    assert capsys.readouterr().out == "0 errors found in 0 xml files\n"


def test_file_walk_git_skip_is_case_sensitive(tmp_path, capsys):
    """
    Only a folder named exactly .git is skipped; .GIT is scanned.

    Pins today's behavior; see the PR for issue #28.
    """
    (tmp_path / ".GIT").mkdir()
    write_bytes(tmp_path / ".GIT" / "inside.bes", b"<BES>")
    assert vbx.validate_all_files(str(tmp_path)) == 1
    assert capsys.readouterr().out.splitlines()[-1] == "1 errors found in 1 xml files"


def test_file_walk_accepts_a_pathlib_folder(walk_tree, capsys):
    """The folder may be a pathlib.Path."""
    assert vbx.validate_all_files(walk_tree) == 2
    assert capsys.readouterr().out.splitlines()[-1] == "2 errors found in 5 xml files"


# ---------------------------------------------------------------------------
# the command line: main(), python -m validate_bes_xml, and the module script
# ---------------------------------------------------------------------------


def test_main_exit_code_and_output(walk_tree, capsys):
    """The main() function prints failures and a summary, exits with the count."""
    with pytest.raises(SystemExit) as wrapped_error:
        vbx.main(str(walk_tree))
    assert wrapped_error.value.code == 2
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "2 errors found in 5 xml files"
    assert "XML Syntax Error in: " in out
    assert "WARNING: no schema to validate " in out


def test_main_clean_folder_exits_zero(tmp_path, capsys):
    """The main() function on a folder with only good content exits 0."""
    write_bytes(tmp_path / "good.bes", read_bytes(paths.GOOD_BES))
    with pytest.raises(SystemExit) as wrapped_error:
        vbx.main(str(tmp_path))
    assert wrapped_error.value.code == 0
    assert capsys.readouterr().out == "0 errors found in 1 xml files\n"


def test_main_exit_code_is_not_capped(tmp_path, capsys):
    """The main() function passes the raw count to sys.exit(), even above 255."""
    for index in range(256):
        write_bytes(tmp_path / ("bad%03d.bes" % index), b"<Unknown/>")
    with pytest.raises(SystemExit) as wrapped_error:
        vbx.main(str(tmp_path))
    assert wrapped_error.value.code == 256
    assert capsys.readouterr().out.splitlines()[-1] == (
        "256 errors found in 256 xml files"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX exit status is 8 bits")
def test_cli_exit_status_wraps_at_256(tmp_path):
    """
    Pins today's behavior: 256 failing files give exit status 0 on POSIX.

    The OS keeps only the low 8 bits of sys.exit(256). See the PR for issue #28.
    """
    for index in range(256):
        write_bytes(tmp_path / ("bad%03d.bes" % index), b"<Unknown/>")
    result = run_cli(str(tmp_path))
    assert result.stdout.splitlines()[-1] == "256 errors found in 256 xml files"
    assert result.returncode == 0


def test_package_main_runs_in_process(walk_tree, monkeypatch, capsys):
    """`python -m validate_bes_xml` scans the cwd and exits with the count."""
    monkeypatch.chdir(walk_tree)
    with pytest.raises(SystemExit) as wrapped_error:
        runpy.run_module("validate_bes_xml", run_name="__main__")
    assert wrapped_error.value.code == 2
    assert capsys.readouterr().out.splitlines()[-1] == "2 errors found in 5 xml files"


def test_module_script_runs_main(walk_tree, monkeypatch, capsys):
    """Running validate_bes_xml.py itself as a script also calls main()."""
    monkeypatch.chdir(walk_tree)
    with pytest.raises(SystemExit) as wrapped_error:
        runpy.run_path(MODULE_FILE, run_name="__main__")
    assert wrapped_error.value.code == 2
    assert capsys.readouterr().out.splitlines()[-1] == "2 errors found in 5 xml files"


def test_importing_module_does_not_run_main(capsys):
    """Importing the module under its own name scans nothing and prints nothing."""
    namespace = runpy.run_path(MODULE_FILE, run_name="not_main")
    assert callable(namespace["main"])
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# the `import lxml` fallback
# ---------------------------------------------------------------------------


def test_import_falls_back_to_plain_lxml_import(monkeypatch):
    """
    If `import lxml.etree` fails, the module imports `lxml` instead.

    That only works when lxml.etree is already loaded, as it is here, since the
    module uses lxml.etree everywhere.
    """
    # a None entry in sys.modules makes `import lxml.etree` raise ImportError
    monkeypatch.setitem(sys.modules, "lxml.etree", None)
    name = "validate_bes_xml_lxml_fallback"
    spec = importlib.util.spec_from_file_location(name, MODULE_FILE)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    assert module.lxml.__name__ == "lxml"
    # the copy has its own Status class, so compare with that, not Status.VALID
    assert module.validate_bes(path=paths.GOOD_BES).status is module.Status.VALID
