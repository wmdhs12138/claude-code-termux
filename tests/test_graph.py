"""tools/ that read and rewrite the Bun standalone module graph."""
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from common import ROOT, EMBED_PRELOAD


class GraphAdaptationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "tools" / "adapt_graph.py"
        spec = importlib.util.spec_from_file_location("adapt_graph", path)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def test_matches_search_opt_in_getter_across_minified_names(self):
        for getter in (
            b"function KKn(){return n().host.launchOptions.searchToolsOptIn()}",
            b"function $Xn(){return n().host.launchOptions.searchToolsOptIn()}",
        ):
            matches = list(self.module.SEARCH_OPT_IN_GETTER.finditer(getter))
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].group(0), getter)

    def test_does_not_match_unrelated_search_tools_text(self):
        data = b"searchToolsOptIn(){return this.#C}"
        self.assertEqual(list(self.module.SEARCH_OPT_IN_GETTER.finditer(data)), [])

    # installLatest() as in 2.1.296, plus braces in a string, a template literal
    # with ${...} and a nested block, which the extent scan must step over.
    INSTALL_LATEST = (
        b'function OGe(e,n=!1,r){if(n)return ht(e,n,r);let s=Ln.of(H().host);'
        b'if(s.inFlight)return t("installLatest: joining in-flight call"),s.inFlight;'
        b'let q="}{",u=`a${{b:1}.b}}`;if(q){u+="}"}'
        b'let h=ht(e,n,r);s.begin(h);let w=()=>{s.reset()};return h.then(w,w),h}'
    )

    def test_finds_install_latest_by_its_log_line(self):
        data = b"function ht(e){return{a:1}}" + self.INSTALL_LATEST + b"function Mn(){}"
        head, end = self.module.install_latest_function(data)
        self.assertEqual(data[head.start():end], self.INSTALL_LATEST)
        self.assertEqual(head.group("fn"), b"OGe")

    def test_install_latest_must_be_found_exactly_once(self):
        for data in (b"function OGe(){}", self.INSTALL_LATEST * 2):
            with self.assertRaises(SystemExit):
                self.module.install_latest_function(data)

    def test_routes_install_latest_to_the_runtime_hook(self):
        getter = b"function KKn(){return n().host.launchOptions.searchToolsOptIn()}"
        modules = [(b"/$bunfs/root/a.js", b"var x=1;" + getter),
                   (b"/$bunfs/root/b.js", b"function ht(){}" + self.INSTALL_LATEST + b"export{OGe};"),
                   (b"/$bunfs/root/c.js", b"var unrelated=1;")]
        payload, records = bytearray(), []
        for name, src in modules:
            src_off = len(payload)
            payload += src
            name_off = len(payload)
            payload += name
            # Nonzero bytecode and module_info, to see which ones are cleared.
            records.append((name_off, len(name), src_off, len(src), 0, 0, 7, 7, 9, 9, 0, 0, 0))
        mod_off = len(payload)
        for rec in records:
            payload += struct.pack("<13I", *rec)
        payload += struct.pack("<QIIIIII", len(payload), mod_off, len(records) * 52, 0, 0, 0, 0)
        payload += b"\n---- Bun! ----\n"
        with tempfile.TemporaryDirectory() as tmp:
            src, dst, report = (Path(tmp) / n for n in ("in.bin", "out.bin", "report.json"))
            src.write_bytes(payload)
            proc = subprocess.run([sys.executable, str(ROOT / "tools" / "adapt_graph.py"), str(src),
                                   str(dst), "--report", str(report)], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            out = dst.read_bytes()
            self.assertEqual(json.loads(report.read_text())["adaptations"],
                             ["search_shadow", "native_updater"])
        self.assertEqual(len(out), len(payload))
        at = payload.index(self.INSTALL_LATEST)
        patched = out[at:at + len(self.INSTALL_LATEST)]
        self.assertTrue(patched.startswith(
            b"function OGe(e,n=!1,r){return globalThis.__claudeTermuxInstallLatest(...arguments)"))
        self.assertTrue(patched.rstrip(b" }").endswith(b"(...arguments)"))
        self.assertTrue(patched.endswith(b" }"))
        self.assertIn(b"export{OGe};", out)
        for i, cleared in enumerate((True, True, False)):
            bytecode = struct.unpack_from("<4I", out, mod_off + i * 52 + 24)
            self.assertEqual(bytecode == (0, 0, 0, 0), cleared, modules[i][0])


class NativeAbiCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "tools" / "check_native_abi.py"
        spec = importlib.util.spec_from_file_location("check_native_abi", path)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    @staticmethod
    def graph(sources, entry=b""):
        # Module 0 is the entry, like /$bunfs/root/cli; runtime/ is embedded
        # into it and the rest load after it, unless entry imports them.
        payload = bytearray()
        records = []
        for name, src in [("/$bunfs/root/cli", entry), *sources]:
            src_off = len(payload)
            payload += src
            name_bytes = name.encode()
            name_off = len(payload)
            payload += name_bytes
            records.append((name_off, len(name_bytes), src_off, len(src)))
        mod_off = len(payload)
        for rec in records:
            payload += struct.pack("<13I", *rec, *([0] * 9))
        payload += struct.pack("<QIIIIII", len(payload), mod_off, len(records) * 52, 0, 0, 0, 0)
        payload += b"\n---- Bun! ----\n"
        return bytes(payload)

    def test_accepts_the_surface_the_polyfill_implements(self):
        src = (
            b'function As(n){if(typeof Bun.ant?.CellSegmenter!=="function")throw Error("x");'
            b"return new Bun.ant.CellSegmenter({})}"
            b"class _d{native=As(aXe);a=this.native.graphemes;b=this.native.sgrKeys;"
            b"c=this.native.sgrCloseKeys;d=this.native.uris;"
            b"e(){this.native.segment(1,2,3);this.native.paint(1,2,3)}"
            b"f(){L0.setCell(1,2,3)}g(){return typeof Bun.ant?.getPeerPid}}"
        )
        report = self.module.analyze(self.graph([("/$bunfs/root/chunk-ink.js", src)]))
        self.assertTrue(report["required"])
        self.assertEqual(report["native_members"],
                         ["graphemes", "paint", "segment", "sgrCloseKeys", "sgrKeys", "uris"])
        self.assertTrue(report["set_cell"])
        self.assertTrue(report["token_seen"])

    def test_ignores_graphs_that_never_construct_cell_segmenter(self):
        src = b'if(typeof Bun.ant?.getPeerPid==="function")x();'
        report = self.module.analyze(self.graph([("/$bunfs/root/chunk-a.js", src)]))
        self.assertFalse(report["required"])
        self.assertFalse(report["token_seen"])
        self.assertIn("getPeerPid", report["bun_ant_members"])

    def test_rejects_cell_segmenter_under_an_unrecognized_spelling(self):
        # A destructured or renamed reference hides every call site from the
        # Bun.ant.* regexes. Without the token_seen guard this reported
        # required=False and waved the build through, silently disabling the
        # whole check -- so it has to fail instead.
        src = b"const {CellSegmenter}=Bun.ant;new CellSegmenter({});x=this.native.segment"
        with self.assertRaisesRegex(self.module.DriftError, "never as Bun.ant.CellSegmenter"):
            self.module.analyze(self.graph([("/$bunfs/root/chunk-ink.js", src)]))

    def test_token_elsewhere_does_not_mask_a_real_match(self):
        # The guard must fire only when the strict spelling is absent. A graph
        # that mentions the token in passing *and* constructs the real thing is
        # an ordinary 2.1.271+ graph and has to keep building.
        strict = (
            b"new Bun.ant.CellSegmenter({});"
            b"x=this.native.segment;y=this.native.paint;a=this.native.graphemes;"
            b"b=this.native.sgrKeys;c=this.native.sgrCloseKeys;d=this.native.uris"
        )
        report = self.module.analyze(
            self.graph(
                [
                    ("/$bunfs/root/chunk-ink.js", strict),
                    ("/$bunfs/root/chunk-notes.js", b"// CellSegmenter is declared by the runtime"),
                ]
            )
        )
        self.assertTrue(report["required"])
        self.assertTrue(report["token_seen"])

    def test_accepts_the_windows_sandbox_probe(self):
        # 2.1.299 shape: reached only on Windows and optional-chained, so the
        # Android runtime needs no implementation.
        src = (
            b'function EU(){let e=I()==="windows"&&typeof Bun<"u"?'
            b"Bun.ant?.windowsSandboxDeniesArg?.():void 0;if(typeof e!==\"string\")return}"
        )
        report = self.module.analyze(self.graph([("/$bunfs/root/chunk-a.js", src)]))
        self.assertIn("windowsSandboxDeniesArg", report["bun_ant_members"])

    def test_accepts_the_windows_mxc_backend(self):
        src = (
            b'function hasMxc(){return getPlatform()==="windows"&&globalThis.Bun?.ant?.mxc!==void 0}'
            b'function getMxc(){return getPlatform()==="windows"?globalThis.Bun?.ant?.mxc:void 0}'
        )
        report = self.module.analyze(self.graph([("/$bunfs/root/chunk-sandbox.js", src)]))
        self.assertIn("mxc", report["bun_ant_members"])

    def test_accepts_the_optional_request_body_serializer(self):
        src = (
            b'function bodyBytes(body){let serialize=Bun.ant?.stringifyToBytes,'
            b'fallbacks=Bun.ant?.stringifyToBytesFallbacks;'
            b'if(serialize===void 0||fallbacks===void 0)return;'
            b'let before=fallbacks(),bytes=serialize(body);if(fallbacks()===before)return bytes}'
        )
        report = self.module.analyze(self.graph([("/$bunfs/root/chunk-api.js", src)]))
        self.assertEqual(report["bun_ant_members"], ["stringifyToBytes", "stringifyToBytesFallbacks"])

    def test_accepts_optional_crash_report_upload_hooks(self):
        src = (
            b'function refreshCrashReporting(enabled){'
            b'if(enabled){globalThis.Bun?.ant?.enableCrashReportUpload?.();return}'
            b'globalThis.Bun?.ant?.disableCrashReportUpload?.()}'
        )
        report = self.module.analyze(self.graph([("/$bunfs/root/chunk-crash.js", src)]))
        self.assertEqual(report["bun_ant_members"], ["disableCrashReportUpload", "enableCrashReportUpload"])

    def test_accepts_windows_fs_at(self):
        src = (
            b'function openWin(e){if(!/^[A-Za-z]:\\/.test(e))return;'
            b'let h=Bun.ant.windowsFsAt.open(0,"\\??\\"+e,0);'
            b'Bun.ant.windowsFsAt.close(h)}'
        )
        report = self.module.analyze(self.graph([("/$bunfs/root/chunk-rg.js", src)]))
        self.assertEqual(report["bun_ant_members"], ["windowsFsAt"])

    def test_accepts_the_2_1_302_interfaces(self):
        # getPlatform() reads platform:"linux" baked in by the bundler, so the
        # Windows and macOS branches below never run on Android. loginTty is
        # reached on Linux and is provided by runtime/35-login-tty.js.
        sources = [
            ("/$bunfs/root/chunk-proc.js",
             b'function XLo(e){try{return Bun.ant.windowsProcessCreationTime(e)??void 0}catch{return}}'
             b'function Cd(e){if(typeof Bun>"u"||typeof Bun.ant?.windowsProcessList!=="function")return;'
             b"let n=Bun.ant.windowsProcessList()}"),
            ("/$bunfs/root/chunk-acl.js",
             b'function lU(){if(I()!=="windows")return null;'
             b'let e=typeof Bun>"u"?void 0:Bun.ant?.windowsFolderSecurity}'),
            # Bun?.ant?: the only read of posixFsAt outside a log message.
            ("/$bunfs/root/chunk-anchor.js",
             b"function kn(){let e=globalThis.Bun?.ant?.posixFsAt;"
             b'return typeof e?.openat==="function"?e:null}'),
            ("/$bunfs/root/chunk-stdout.js",
             b'case"macos":{let d=Y(e)}function Y(e){try{return Bun.ant.ttyName(e)??void 0}catch{return}}'),
            ("/$bunfs/root/chunk-ctty.js",
             b'let e;try{e=Bun.ant.loginTty(0)}catch(n){return"ffi_unavailable"}'
             b'if(!e)return"failed";return"acquired"'),
        ]
        report = self.module.analyze(self.graph(sources))
        for member in ("loginTty", "posixFsAt", "ttyName", "windowsFolderSecurity",
                       "windowsProcessCreationTime", "windowsProcessList"):
            self.assertIn(member, report["bun_ant_members"])

    def test_accepts_the_macos_held_directory_spawn(self):
        # 2.1.317 Grep/Glob: the held-directory branch needs O_NOFOLLOW_ANY,
        # baked in as 0 (Xre) in the linux-arm64 bundle, so spawnDirFd stays
        # unset on Android and ripgrep is spawned by path.
        sources = [
            ("/$bunfs/root/chunk-open.js",
             b'if(!z&&Xre!==0&&_$())if(typeof Bun<"u"&&typeof Bun.ant?.withThreadWorkingDirectory==="function")'
             b'{O=await v$(Z,Fd.O_RDONLY|Fd.O_DIRECTORY|Xre)}else{t("this runtime lacks '
             b'Bun.ant.withThreadWorkingDirectory")}'),
            ("/$bunfs/root/chunk-spawn.js",
             b'if(I===void 0)Ce=V0(D,Z,pe);else{try{if(typeof Bun<"u")'
             b"Bun.ant?.withThreadWorkingDirectory?.(I,()=>{Ce=V0(D,Z,pe)})}catch(Dt){throw Dt}}"),
        ]
        report = self.module.analyze(self.graph(sources))
        self.assertIn("withThreadWorkingDirectory", report["bun_ant_members"])

    # 2.1.319 node:vm hardening, which runtime/45-vm-context-global.js serves.
    VM_GUARD = (b'import{isContext as c}from"vm";var{isProxy:u}=d,s=c,'
                b'r=typeof Bun>"u"?void 0:Bun.ant?.isVmContextGlobal,f=Hp();'
                b'function eYi(t,e){if(e!==void 0&&f&&!s(e)&&r?.(e)!==!0)throw Error('
                b'"Refusing to make a node:vm context: this Bun cannot recognize a context\'s global")}')

    def test_accepts_the_vm_context_global_hook(self):
        report = self.module.analyze(self.graph(
            [("/$bunfs/root/chunk-env.js", b'process.env.X="1";'),
             ("/$bunfs/root/chunk-vm.js", self.VM_GUARD)],
            entry=b'import"/$bunfs/root/chunk-env.js";await import("/$bunfs/root/chunk-vm.js")'))
        self.assertIn("isVmContextGlobal", report["bun_ant_members"])
        self.assertEqual(report["entry_static_closure"], 2)

    def test_rejects_a_bun_ant_read_the_entry_imports_statically(self):
        # Statically imported modules are evaluated before the entry module's
        # body, where runtime/ lives: r would keep undefined. Every spelling of
        # a static import counts, however deep, but import() does not.
        for entry in (b'import"/$bunfs/root/chunk-vm.js";',
                      b'import{eYi}from"/$bunfs/root/chunk-vm.js";',
                      b'import*as v from"/$bunfs/root/chunk-vm.js";',
                      b'console.log(1);import{x}from"/$bunfs/root/chunk-mid.js";'):
            with self.subTest(entry=entry), \
                    self.assertRaisesRegex(self.module.DriftError, r"chunk-vm\.js read\(s\) Bun\.ant"):
                self.module.analyze(self.graph(
                    [("/$bunfs/root/chunk-vm.js", self.VM_GUARD),
                     ("/$bunfs/root/chunk-mid.js", b'import{eYi}from"/$bunfs/root/chunk-vm.js";var x=1')],
                    entry=entry))

    def test_rejects_unknown_bun_ant_interface(self):
        src = b'new Bun.ant.CellSegmenter({}); Bun.ant.TerminalReader'
        with self.assertRaisesRegex(self.module.DriftError, "TerminalReader"):
            self.module.analyze(self.graph([("/$bunfs/root/chunk-ink.js", src)]))

    def test_rejects_new_native_member(self):
        src = (
            b'new Bun.ant.CellSegmenter({});'
            b"x=this.native.segment;y=this.native.paint;a=this.native.graphemes;"
            b"b=this.native.sgrKeys;c=this.native.sgrCloseKeys;d=this.native.uris;"
            b"z=this.native.measure"
        )
        with self.assertRaisesRegex(self.module.DriftError, "measure"):
            self.module.analyze(self.graph([("/$bunfs/root/chunk-ink.js", src)]))

    def test_rejects_missing_native_member(self):
        src = (
            b'new Bun.ant.CellSegmenter({});'
            b"x=this.native.segment;y=this.native.paint;"
            b"a=this.native.graphemes;b=this.native.sgrKeys;c=this.native.sgrCloseKeys"
        )
        with self.assertRaisesRegex(self.module.DriftError, "uris"):
            self.module.analyze(self.graph([("/$bunfs/root/chunk-ink.js", src)]))

    # 2.1.294 layout: the constructor sits alone in a shared chunk exporting a
    # factory, and the Ink chunk that calls the native members imports it.
    SPLIT_FACTORY = (
        b'function TRn(e,n){if(typeof Bun.ant?.CellSegmenter!=="function")throw Error("x");'
        b"return new Bun.ant.CellSegmenter({substitute:e,screen:n})}var lvt=16384;export{lvt,TRn};"
    )
    SPLIT_INK = (
        b'import{lvt,TRn}from"/$bunfs/root/chunk-factory.js";'
        b"class _d{native=TRn(a,b);a=this.native.graphemes;b=this.native.sgrKeys;"
        b"c=this.native.sgrCloseKeys;d=this.native.uris;"
        b"e(){this.native.segment(1,2,3);this.native.paint(1,2,3)}f(){L0.setCell(1,2,3)}}"
    )

    def test_follows_constructor_hoisted_into_a_shared_chunk(self):
        report = self.module.analyze(self.graph([
            ("/$bunfs/root/chunk-factory.js", self.SPLIT_FACTORY),
            ("/$bunfs/root/chunk-ink.js", self.SPLIT_INK),
        ]))
        self.assertEqual(report["modules"], ["/$bunfs/root/chunk-factory.js"])
        self.assertEqual(report["consumer_modules"], ["/$bunfs/root/chunk-ink.js"])
        self.assertEqual(report["native_members"],
                         ["graphemes", "paint", "segment", "sgrCloseKeys", "sgrKeys", "uris"])
        self.assertTrue(report["set_cell"])

    def test_rejects_new_native_member_in_an_importing_chunk(self):
        ink = self.SPLIT_INK.replace(b"f(){", b"m(){this.native.measure()}f(){")
        with self.assertRaisesRegex(self.module.DriftError, "measure"):
            self.module.analyze(self.graph([
                ("/$bunfs/root/chunk-factory.js", self.SPLIT_FACTORY),
                ("/$bunfs/root/chunk-ink.js", ink),
            ]))

    def test_ignores_modules_that_import_only_the_shared_constants(self):
        # In 2.1.294 ~350 modules import the factory chunk for its constants,
        # and the graph has an unrelated `.native.test`. Matching on the chunk
        # path instead of the factory would scan all of them and invite a
        # false drift.
        report = self.module.analyze(self.graph([
            ("/$bunfs/root/chunk-factory.js", self.SPLIT_FACTORY),
            ("/$bunfs/root/chunk-ink.js", self.SPLIT_INK),
            ("/$bunfs/root/chunk-other.js",
             b'import{lvt}from"/$bunfs/root/chunk-factory.js";x.native.test(lvt)'),
        ]))
        self.assertEqual(report["consumer_modules"], ["/$bunfs/root/chunk-ink.js"])
        self.assertNotIn("test", report["native_members"])

    def test_follows_a_renamed_factory_export(self):
        factory = self.SPLIT_FACTORY.replace(b"export{lvt,TRn}", b"export{lvt,TRn as Mk}")
        ink = self.SPLIT_INK.replace(b"import{lvt,TRn}", b"import{lvt,Mk as TRn}")
        report = self.module.analyze(self.graph([
            ("/$bunfs/root/chunk-factory.js", factory),
            ("/$bunfs/root/chunk-ink.js", ink),
        ]))
        self.assertEqual(report["consumer_modules"], ["/$bunfs/root/chunk-ink.js"])


class EmbeddedPreloadTests(unittest.TestCase):
    @staticmethod
    def graph():
        payload = bytearray()
        records = []
        for name, source in ((b"dep", b"export default 1"), (b"entry", b"console.log('entry')")):
            source_at = len(payload)
            payload += source
            name_at = len(payload)
            payload += name
            records.append((name_at, len(name), source_at, len(source)))
        modules_at = len(payload)
        for name_at, name_len, source_at, source_len in records:
            payload += struct.pack(
                "<13I", name_at, name_len, source_at, source_len, *([0] * 9)
            )
        payload += struct.pack(
            "<QIIIIII", len(payload), modules_at, len(records) * 52, 1, 0, 0, 0
        )
        payload += b"\n---- Bun! ----\n"
        return bytes(payload)

    def test_embeds_preload_in_entry_and_repairs_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            graph = root / "graph.bin"
            preload = root / "preload.js"
            output = root / "output.bin"
            report = root / "report.json"
            graph.write_bytes(self.graph())
            preload.write_text("globalThis.compat = true;")
            proc = subprocess.run(
                [sys.executable, str(EMBED_PRELOAD), str(graph), str(preload),
                 str(output), "--report", str(report)],
                text=True,
                capture_output=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = output.read_bytes()
            offsets_at = len(data) - 48
            byte_count, modules_at, modules_len, entry, *_ = struct.unpack_from(
                "<QIIIIII", data, offsets_at
            )
            self.assertEqual(byte_count, offsets_at)
            self.assertEqual(modules_len, 104)
            self.assertEqual(entry, 1)
            entry_record = modules_at + entry * 52
            source_at, source_len = struct.unpack_from("<II", data, entry_record + 8)
            source = data[source_at:source_at + source_len]
            self.assertTrue(source.startswith(b"globalThis.compat = true;"))
            self.assertTrue(source.endswith(b"console.log('entry')"))
            self.assertEqual(struct.unpack_from("<II", data, entry_record + 24), (0, 0))
            self.assertFalse(json.loads(report.read_text())["runtime_external_preload_required"])


if __name__ == "__main__":
    unittest.main()
