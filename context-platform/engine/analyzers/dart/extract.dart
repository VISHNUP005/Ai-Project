// Parse-only syntax extractor. Reads {"files": {path: source}} on stdin, writes JSON facts on stdout.
// It uses parseString (no resolution, no package fetching for the analysed code) and never runs anything.
import 'dart:convert';
import 'dart:io';

import 'package:analyzer/dart/analysis/utilities.dart';
import 'package:analyzer/dart/ast/ast.dart';
import 'package:analyzer/dart/ast/visitor.dart';
import 'package:analyzer/source/line_info.dart';

const extractorVersion = '1';

class Ctx {
  Ctx(this.info);
  final LineInfo info;
  int line(int offset) => info.getLocation(offset).lineNumber;
}

String clip(String s, [int n = 90]) {
  s = s.replaceAll(RegExp(r'\s+'), ' ');
  return s.length <= n ? s : '${s.substring(0, n - 1)}…';
}

/// Source of a string literal with every interpolation shown as {expr}; null if [e] is not a string literal.
String? template(Expression e) {
  if (e is SimpleStringLiteral) return e.value;
  if (e is AdjacentStrings) {
    final parts = e.strings.map(template).toList();
    return parts.contains(null) ? null : parts.join();
  }
  if (e is StringInterpolation) {
    final b = StringBuffer();
    for (final el in e.elements) {
      if (el is InterpolationString) {
        b.write(el.value);
      } else if (el is InterpolationExpression) {
        b.write('{${el.expression.toSource()}}');
      }
    }
    return b.toString();
  }
  return null;
}

Map<String, dynamic> typeRef(TypeAnnotation? t) {
  if (t is NamedType) {
    return {
      'name': t.name2.lexeme,
      'prefix': t.importPrefix?.name.lexeme,
      'args': (t.typeArguments?.arguments ?? []).map((a) => a is NamedType ? a.name2.lexeme : a.toSource()).toList(),
      'nullable': t.question != null,
    };
  }
  return {'name': t?.toSource(), 'prefix': null, 'args': [], 'nullable': false};
}

class BodyCollector extends RecursiveAstVisitor<void> {
  BodyCollector(this.ctx);
  final Ctx ctx;
  final calls = <Map<String, dynamic>>[];
  final types = <Map<String, dynamic>>[];

  @override
  void visitMethodInvocation(MethodInvocation node) {
    final args = <Map<String, dynamic>>[];
    final named = <String>[];
    var i = 0;
    for (final a in node.argumentList.arguments) {
      if (a is NamedExpression) {
        named.add(a.name.label.name);
      } else if (i < 3) {
        final t = template(a);
        args.add(t != null ? {'kind': 'string', 'value': t} : {'kind': 'other', 'text': clip(a.toSource())});
        i++;
      }
    }
    calls.add({
      'line': ctx.line(node.offset),
      'target': node.target == null ? null : clip(node.target!.toSource(), 60),
      'name': node.methodName.name,
      'type_args': (node.typeArguments?.arguments ?? []).map((a) => a is NamedType ? a.name2.lexeme : a.toSource()).toList(),
      'args': args,
      'named': named,
    });
    super.visitMethodInvocation(node);
  }

  @override
  void visitInstanceCreationExpression(InstanceCreationExpression node) {
    final t = node.constructorName.type;
    calls.add({
      'line': ctx.line(node.offset),
      'target': null,
      'name': t.name2.lexeme,
      'new': true,
      'type_args': (t.typeArguments?.arguments ?? []).map((a) => a is NamedType ? a.name2.lexeme : a.toSource()).toList(),
      'args': [],
      'named': node.argumentList.arguments.whereType<NamedExpression>().map((a) => a.name.label.name).toList(),
    });
    super.visitInstanceCreationExpression(node);
  }

  @override
  void visitNamedType(NamedType node) {
    types.add({
      'line': ctx.line(node.offset),
      'name': node.name2.lexeme,
      'prefix': node.importPrefix?.name.lexeme,
      'in_type_args': node.parent is TypeArgumentList,
    });
    super.visitNamedType(node);
  }
}

Map<String, dynamic> body(Ctx ctx, AstNode node) {
  final c = BodyCollector(ctx);
  node.accept(c);
  return {'calls': c.calls, 'types': c.types};
}

List<Map<String, dynamic>> params(FormalParameterList? list) {
  final out = <Map<String, dynamic>>[];
  for (final p in list?.parameters ?? <FormalParameter>[]) {
    final fp = p is DefaultFormalParameter ? p.parameter : p;
    String? type;
    var thisField = false;
    if (fp is SimpleFormalParameter) {
      type = fp.type?.toSource();
    } else if (fp is FieldFormalParameter) {
      type = fp.type?.toSource();
      thisField = true;
    }
    out.add({
      'name': fp.name?.lexeme,
      'type': type,
      'this_field': thisField,
      'named': p.isNamed,
      'required': p.isRequired,
    });
  }
  return out;
}

Map<String, dynamic> method(Ctx ctx, ClassMember m) {
  if (m is MethodDeclaration) {
    return {
      'name': m.name.lexeme,
      'line': ctx.line(m.offset),
      'end_line': ctx.line(m.end),
      'return_type': m.returnType?.toSource(),
      'params': params(m.parameters),
      'static': m.isStatic,
      'getter': m.isGetter,
      'setter': m.isSetter,
      'is_async': m.body.isAsynchronous,
      ...body(ctx, m.body),
    };
  }
  final c = m as ConstructorDeclaration;
  return {
    'name': c.name == null ? '' : c.name!.lexeme,
    'line': ctx.line(c.offset),
    'end_line': ctx.line(c.end),
    'constructor': true,
    'params': params(c.parameters),
    'field_inits': c.initializers
        .whereType<ConstructorFieldInitializer>()
        .map((i) => {'field': i.fieldName.name, 'from': i.expression is SimpleIdentifier ? i.expression.toSource() : null})
        .toList(),
    'is_async': false,
    ...body(ctx, c),
  };
}

List<Map<String, dynamic>> fields(Ctx ctx, ClassMember m) {
  if (m is! FieldDeclaration) return [];
  final list = m.fields;
  return list.variables.map((v) {
    final init = v.initializer;
    return {
      'name': v.name.lexeme,
      'type': list.type?.toSource(),
      'line': ctx.line(v.offset),
      'final': list.isFinal || list.isConst,
      'static': m.isStatic,
      'const': list.isConst,
      'string_value': init == null ? null : template(init),
      'init': init == null ? null : clip(init.toSource()),
    };
  }).toList();
}

Map<String, dynamic> classFact(Ctx ctx, CompilationUnitMember d) {
  late final String name;
  late final String kind;
  late final List<ClassMember> members;
  Map<String, dynamic>? ext;
  var impl = <Map<String, dynamic>>[];
  var withs = <Map<String, dynamic>>[];
  var abstract = false;
  if (d is ClassDeclaration) {
    name = d.name.lexeme;
    kind = 'class';
    members = d.members;
    ext = d.extendsClause == null ? null : typeRef(d.extendsClause!.superclass);
    impl = (d.implementsClause?.interfaces ?? <NamedType>[]).map<Map<String, dynamic>>(typeRef).toList();
    withs = (d.withClause?.mixinTypes ?? <NamedType>[]).map<Map<String, dynamic>>(typeRef).toList();
    abstract = d.abstractKeyword != null;
  } else if (d is MixinDeclaration) {
    name = d.name.lexeme;
    kind = 'mixin';
    members = d.members;
  } else {
    final e = d as EnumDeclaration;
    name = e.name.lexeme;
    kind = 'enum';
    members = e.members;
  }
  return {
    'name': name,
    'kind': kind,
    'line': ctx.line(d.offset),
    'end_line': ctx.line(d.end),
    'abstract': abstract,
    'extends': ext,
    'implements': impl,
    'with': withs,
    'enum_values': d is EnumDeclaration ? d.constants.map((c) => c.name.lexeme).toList() : [],
    'fields': members.expand((m) => fields(ctx, m)).toList(),
    'methods': members.where((m) => m is MethodDeclaration || m is ConstructorDeclaration).map((m) => method(ctx, m)).toList(),
  };
}

Map<String, dynamic> fileFacts(String path, String source) {
  final r = parseString(content: source, path: path, throwIfDiagnostics: false);
  final ctx = Ctx(r.lineInfo);
  final unit = r.unit;
  final classes = <Map<String, dynamic>>[];
  final functions = <Map<String, dynamic>>[];
  final topVars = <Map<String, dynamic>>[];
  for (final d in unit.declarations) {
    if (d is ClassDeclaration || d is MixinDeclaration || d is EnumDeclaration) {
      classes.add(classFact(ctx, d));
    } else if (d is FunctionDeclaration) {
      functions.add({
        'name': d.name.lexeme,
        'line': ctx.line(d.offset),
        'end_line': ctx.line(d.end),
        'return_type': d.returnType?.toSource(),
        'params': params(d.functionExpression.parameters),
        'is_async': d.functionExpression.body.isAsynchronous,
        ...body(ctx, d.functionExpression.body),
      });
    } else if (d is TopLevelVariableDeclaration) {
      for (final v in d.variables.variables) {
        topVars.add({'name': v.name.lexeme, 'line': ctx.line(v.offset), 'string_value': v.initializer == null ? null : template(v.initializer!)});
      }
    }
  }
  return {
    'imports': unit.directives
        .whereType<ImportDirective>()
        .map((i) => {'uri': i.uri.stringValue, 'as': i.prefix?.name, 'line': ctx.line(i.offset)})
        .toList(),
    'classes': classes,
    'functions': functions,
    'top_level': topVars,
    'syntax_errors': r.errors.map((e) => {'line': ctx.line(e.offset), 'message': clip(e.message, 120)}).toList(),
  };
}

Future<void> main() async {
  final input = jsonDecode(await utf8.decoder.bind(stdin).join()) as Map<String, dynamic>;
  final out = <String, dynamic>{};
  final failed = <String, String>{};
  (input['files'] as Map<String, dynamic>).forEach((path, source) {
    try {
      out[path] = fileFacts(path, source as String);
    } catch (e) {
      failed[path] = clip('$e', 160);
    }
  });
  stdout.write(jsonEncode({'extractor_version': extractorVersion, 'files': out, 'failed': failed}));
}
