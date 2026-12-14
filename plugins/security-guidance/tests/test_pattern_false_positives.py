# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""Ordinary code that the edit warnings used to fire on, next to the real uses
that still have to."""
import time

import pytest

import security_reminder_hook as hook

EVAL, FUNCTION, INNER, OUTER, EXEC = (
    "eval_injection", "new_function_injection", "innerHTML_xss", "outerHTML_xss",
    "child_process_exec")


def fired(path, content):
    return [rule for rule, _ in hook.check_patterns(path, content)]


QUIET = [
    ("t.js", "await page.$$eval('.btn', ns => ns.length)\n"),
    ("t.js", "await page.$eval('#id', e => e.tagName)\n"),
    ("t.ts", "await page.$eval('a', (el: HTMLLinkElement) => el.href)\n"),
    ("t.ts", "await page.$eval('a', (el): string => el.href)\n"),
    ("t.js", "await page.$eval(\n  '.row',\n  async function (el) { return el.id }\n)\n"),
    ("t.js", "await frame.$$eval(`.row a`, (els, min) => els.length > min, 3)\n"),
    ("t.js", "await handle.$eval('[a=\"b\"]', async ({ href }) => href)\n"),
    ("t.js", "const r = new FunctionRegistry()\n"),
    ("t.tsx", "const c = new FunctionComponent()\n"),
    ("t.js", "return new Function_(a)\n"),
    ("t.js", "if (el.innerHTML === expected) { pass() }\n"),
    ("t.js", "if (el.innerHTML == expected) { pass() }\n"),
    ("t.js", "if (el.innerHTML=== expected) { pass() }\n"),
    ("t.js", "expect(el.outerHTML === golden).toBe(true)\n"),
    ("t.js", "if (el.innerHTML  === expected) { pass() }\n"),
    ("t.js", "if (el.innerHTML\n    !== expected) { pass() }\n"),
    ("t.js", "s += el.innerHTML\n"),
    # innerHTML set to a string written out in the code, or to sanitized HTML.
    ("t.js", "list.innerHTML = '';\n"),
    ("t.js", "list.innerHTML = ''\nrender()\n"),
    ("t.js", "list.innerHTML = ``\r\n\r\n}\r\n"),
    ("t.js", 'el.innerHTML = "<a href=\'#\'>it\\"s</a>";\n'),
    ("t.js", "el.innerHTML =\n  '<p class=\"a\">a, b + c</p>';\n"),
    ("t.ts", "el.innerHTML = `\n  <div>\n    <p>$5</p>\n  </div>\n`;\n"),
    ("t.js", "const clear = () => { el.innerHTML = '' }\n"),
    ("t.js", "if (el) (el.innerHTML = ''), next()\n"),
    ("t.js", "open ? el.innerHTML = '<b>a</b>' : close()\n"),
    ("t.js", "el.innerHTML = DOMPurify.sanitize(html);\n"),
    ("t.js", "el.innerHTML = DOMPurify.sanitize(marked.parse(html, options));\n"),
    ("t.js", "el.innerHTML = DOMPurify.sanitize(marked.parse(text))\nshow()\n"),
    # execFile() starts the program itself: the warning recommends it.
    ("t.js", "child_process.execFile('git', ['status'], cb)\n"),
    ("t.js", "child_process.execFileSync('git', ['status'])\n"),
    ("t.js", "const run = util.promisify(child_process.execFile)\n"),
    ("t.js", "child_process.execFile('git', [a], { shell: false })\n"),
    ("t.js", "child_process.execFile('git', [a], { 'shell': false })\n"),
    ("t.js", "// use child_process.execFile instead\n"),
]

CAUGHT = [
    (EVAL, "c.js", "const v = eval(userInput)\n"),
    (EVAL, "c.py", "v = eval(user_input)\n"),
    # AngularJS evaluates an expression string, on whatever the scope is called.
    (EVAL, "c.js", "$scope.$eval(attrs.expr)\n"),
    (EVAL, "c.js", "scope.$eval(userInput)\n"),
    (EVAL, "c.js", "this.$eval(expr)\n"),
    (EVAL, "c.js", "element.scope().$eval(expr)\n"),
    (EVAL, "c.js", "scope.$parent.$eval(expr, { $event: ev })\n"),
    (EVAL, "c.js", "scope.$eval(expr, locals)\n"),
    (EVAL, "c.js", "const $eval = eval; $eval(code)\n"),
    # A page function given as a string, or by name.
    (EVAL, "c.js", "await page.$eval('a', 'e => ' + body)\n"),
    (EVAL, "c.js", "await page.$eval('a', readHref)\n"),
    # An expression or selector that is not a constant.
    (EVAL, "c.js", "scope.$eval(expr, () => x)\n"),
    (EVAL, "c.js", "$eval(code, x => 1)\n"),
    (EVAL, "c.js", "scope.$eval('cb(' + x + ')', cb => 1)\n"),
    (EVAL, "c.js", "scope.$eval(`cb(${x})`, cb => 1)\n"),
    # An eval inside or after the page function call.
    (EVAL, "c.js", "await page.$eval('a', el => eval(el.dataset.code))\n"),
    (EVAL, "c.js", "await page.$eval(eval(sel), el => el.id)\n"),
    (EVAL, "c.js", "await page.$eval('a', el => el.id)\nscope.$eval(expr)\n"),
    (EVAL, "c.js", "await page.$eval('a', el => el.id)\neval(code)\n"),
    # The shape only excuses `$eval(`.
    (EVAL, "c.js", "eval('a', el => el.id)\n"),
    (FUNCTION, "c.js", "const f = new Function('a', body)\n"),
    (FUNCTION, "c.js", "const f = new Function ('a', body)\n"),
    (FUNCTION, "c.ts", "const f = new Function<any>(body)\n"),
    (FUNCTION, "c.js", "const f = new Function`return 1`\n"),
    (FUNCTION, "c.js", "Reflect.apply(new Function, null, [])\n"),
    (FUNCTION, "c.js", "new Function"),
    (FUNCTION, "c.js", "new FunctionConstructor(body)\n"),
    (FUNCTION, "c.js", "new FunctionRegistry(); new Function(body)\n"),
    (INNER, "c.js", "el.innerHTML = html\n"),
    (INNER, "c.js", "el.innerHTML=html\n"),
    (INNER, "c.js", "el.innerHTML =\n  html\n"),
    (INNER, "c.js", "el.innerHTML ="),
    (INNER, "c.js", "if (el.innerHTML === a) el.innerHTML = b\n"),
    (OUTER, "c.js", "el.outerHTML = html\n"),
    (OUTER, "c.js", "el.outerHTML=html\n"),
    (OUTER, "c.js", "if (el.outerHTML !== a && el.outerHTML === c) el.outerHTML = b\n"),
    # Appending is an assignment too, however it is spaced.
    (INNER, "c.js", "el.innerHTML += html\n"),
    (INNER, "c.js", "el.innerHTML+=html\n"),
    (INNER, "c.js", "el.innerHTML  = html\n"),
    (INNER, "c.js", "el.innerHTML\t= html\n"),
    (INNER, "c.js", "el.innerHTML\r\n  += html\n"),
    # A string that the value does not end with.
    (INNER, "c.js", "el.innerHTML = '<b>' + name + '</b>';\n"),
    (INNER, "c.js", "el.innerHTML = '<b>'\n  + name\n"),
    (INNER, "c.js", "el.innerHTML = '<b>' // bold\n  + name\n"),
    (INNER, "c.js", "el.innerHTML = '<b>' /* bold */ + name\n"),
    (INNER, "c.js", "el.innerHTML = '' || html;\n"),
    (INNER, "c.js", "el.innerHTML = '' ?? html;\n"),
    (INNER, "c.js", "el.innerHTML = '<b>x</b>'.replace('x', name);\n"),
    (INNER, "c.js", "el.innerHTML = '<b>x</b>'\n  .replace('x', name);\n"),
    (INNER, "c.js", "el.innerHTML = '<b>'\n  ['concat'](name);\n"),
    (INNER, "c.js", "el.innerHTML = open ? '' : html;\n"),
    (INNER, "c.js", "el.innerHTML = `<b>${name}</b>`;\n"),
    (INNER, "c.js", "el.innerHTML = `\n  <p>a</p>\n  <p>${name}</p>\n`;\n"),
    (INNER, "c.js", "el.innerHTML = html`<b></b>`;\n"),
    (INNER, "c.js", "el.innerHTML += '<b>a</b>';\n"),
    (INNER, "c.js", "a.innerHTML = b.innerHTML = html;\n"),
    (INNER, "c.js", "el.innerHTML = '';\nel.innerHTML = html;\n"),
    (INNER, "c.js", "el.innerHTML = html;\nel.innerHTML = '';\n"),
    # An edit that stops at the string says nothing about what follows it.
    (INNER, "c.js", "el.innerHTML = '<b>'"),
    (INNER, "c.js", "el.innerHTML = '<b>'\n"),
    # Sanitized, then changed, or with options.
    (INNER, "c.js", "el.innerHTML = DOMPurify.sanitize(a) + b;\n"),
    (INNER, "c.js", "el.innerHTML = DOMPurify.sanitize(a).replace('x', b);\n"),
    (INNER, "c.js", "el.innerHTML = DOMPurify.sanitize(a, { ADD_TAGS: ['script'] });\n"),
    (INNER, "c.js", "el.innerHTML = DOMPurify.sanitize(a, options);\n"),
    (INNER, "c.js", "el.innerHTML = DOMPurify.sanitize(f(a), config.loose);\n"),
    (INNER, "c.js", "el.innerHTML = DOMPurify.sanitize(...args);\n"),
    # Code that builds code: the quotes are not a string of their own.
    (INNER, "c.js", "run(\"el.innerHTML = '\" + html + \"';\")\n"),
    (INNER, "c.js", "run(\"el.innerHTML = '\", html, \"';\")\n"),
    (INNER, "c.js", "run(\"el.innerHTML = '\".concat(html).concat(\"';\"))\n"),
    (INNER, "c.js", "w(\"el.innerHTML = '\"); w(html); w(\"';\");\n"),
    (INNER, "c.js", "run(util.format(\"el.innerHTML = '%s';\", html))\n"),
    (INNER, "c.js", "run(`el.innerHTML = '${html}';`)\n"),
    (INNER, "c.js", "page = \"<script>el.innerHTML = '{{ html }}';</script>\"\n"),
    (INNER, "c.js", "page = \"<script>el.innerHTML = '<%- html %>';</script>\"\n"),
    # Vue binds an attribute to code: this is the variable rawHtml.
    (INNER, "c.vue", "<div\n  .innerHTML=\"rawHtml\"\n  class=\"box\"\n/>\n"),
    (INNER, "c.vue", "<template lang='pug'>\ndiv(.innerHTML=\"rawHtml\")\n</template>\n"),
    (OUTER, "c.js", "el.outerHTML += html\n"),
    (OUTER, "c.js", "el.outerHTML\n  = html\n"),
    (EXEC, "c.js", "child_process.exec(`ls ${dir}`, cb)\n"),
    (EXEC, "c.js", "child_process.execSync(`ls ${dir}`)\n"),
    (EXEC, "c.js", "const run = promisify(child_process.exec)\n"),
    (EXEC, "c.js", "child_process.exec.call(null, cmd)\n"),
    (EXEC, "c.js", "(child_process.exec as any)(cmd)\n"),
    (EXEC, "c.js", "exec(cmd)\n"),
    (EXEC, "c.js", "cp.execSync(cmd)\n"),
    (EXEC, "c.js", "child_process.execFile('a', [])\nchild_process.exec(cmd)\n"),
    # execFile() through a shell is exec().
    (EXEC, "c.js", "child_process.execFile(cmd, args, { shell: true }, cb)\n"),
    (EXEC, "c.js", "child_process.execFileSync(cmd, [], {\n  stdio: 'inherit',\n  shell: true,\n})\n"),
    (EXEC, "c.js", "child_process.execFile(cmd, { shell: '/bin/bash' })\n"),
    (EXEC, "c.js", "child_process.execFile('sh', ['-c', cmd], cb)\n"),
    (EXEC, "c.js", "child_process.execFileSync('/bin/bash', ['-lc', cmd])\n"),
    (EXEC, "c.js", "child_process.execFile('cmd.exe', ['/c', cmd])\n"),
    (EXEC, "c.js", "child_process.execFile('CMD.EXE', ['/c', cmd])\n"),
    (EXEC, "c.js", "child_process.execFile('/bin/ash', ['-c', cmd])\n"),
    (EXEC, "c.js", "child_process.execFile('fish', ['-c', cmd])\n"),
    (EXEC, "c.js", "child_process.execFile(process.env.SHELL, ['-c', cmd])\n"),
    (EXEC, "c.js", "child_process.execFileSync(process.env.ComSpec, ['/c', cmd])\n"),
    (EXEC, "c.js", "options.shell = true\nchild_process.execFileSync(command, args, options)\n"),
    (EXEC, "c.js", "const s = '/bin/sh'\nchild_process.execFile(s, ['-c', cmd])\n"),
]


@pytest.mark.parametrize("path,content", QUIET)
def test_ordinary_code_gets_no_warning(path, content):
    assert fired(path, content) == []


@pytest.mark.parametrize("rule,path,content", CAUGHT)
def test_real_use_still_warns_once(rule, path, content):
    assert fired(path, content).count(rule) == 1


@pytest.mark.parametrize("path,unit", [
    ("t.js", "$eval("), ("t.js", "$eval('"), ("t.js", "$eval(`"), ("t.js", "$eval('a',("),
    ("t.js", "$eval('a' "), ("t.js", "$eval('a',(b): "), ("t.js", ".innerHTML "),
    ("t.js", ".innerHTML = '"), ("t.js", ".innerHTML = `a "), ("t.js", ".innerHTML = ''\n"),
    ("t.js", ".innerHTML = DOMPurify.sanitize(("), ("t.js", ".innerHTML = '\\'"),
    ("t.js", ".innerHTML" + " " * 5000), ("t.js", "child_process.execFile("),
    ("t.js", "shell "), ("t.js", "'sh' "), ("t.js", "shell" + " " * 30),
])
def test_repeated_openings_stay_quick(path, unit):
    start = time.monotonic()
    hook.check_patterns(path, unit * (200_000 // len(unit)))
    assert time.monotonic() - start < 5
