"""

uritemplate.template
====================

This module contains the essential inner workings of uritemplate.

What treasures await you:

- URITemplate class

You see a treasure chest of knowledge in front of you.
What do you do?
>

"""

import re
import typing as t

from uritemplate import orderedset
from uritemplate import variable

template_re = re.compile("{([^}]+)}")


def _merge(
    var_dict: t.Optional[variable.VariableValueMapping],
    overrides: variable.VariableValueMapping,
) -> variable.VariableValueMapping:
    if var_dict:
        opts = dict(var_dict)
        opts.update(overrides)
        return opts
    return overrides


class URITemplate:
    """This parses the template and will be used to expand it.

    This is the most important object as the center of the API.

    Example::

        from uritemplate import URITemplate
        import requests


        t = URITemplate(
            'https://api.github.com/users/sigmavirus24/gists{/gist_id}'
        )
        uri = t.expand(gist_id=123456)
        resp = requests.get(uri)
        for gist in resp.json():
            print(gist['html_url'])

    Please note::

        str(t)
        # 'https://api.github.com/users/sigmavirus24/gists{/gistid}'
        repr(t)  # is equivalent to
        # URITemplate(str(t))
        # Where str(t) is interpreted as the URI string.

    Also, ``URITemplates`` are hashable so they can be used as keys in
    dictionaries.

    """

    def __init__(self, uri: str):
        #: The original URI to be parsed.
        self.uri: str = uri
        #: A list of the variables in the URI. They are stored as
        #: :class:`~uritemplate.variable.URIVariable`\ s
        self.variables: t.List[variable.URIVariable] = [
            variable.URIVariable(m.groups()[0])
            for m in template_re.finditer(self.uri)
        ]
        #: A set of variable names in the URI.
        self.variable_names = orderedset.OrderedSet()
        for var in self.variables:
            for name in var.variable_names:
                self.variable_names.add(name)

    def __repr__(self) -> str:
        return 'URITemplate("%s")' % self

    def __str__(self) -> str:
        return self.uri

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, URITemplate):
            return NotImplemented
        return self.uri == other.uri

    def __hash__(self) -> int:
        return hash(self.uri)

    def _expand(
        self, var_dict: variable.VariableValueMapping, replace: bool
    ) -> str:
        if not self.variables:
            return self.uri

        expansion = var_dict
        expanded: t.Dict[str, str] = {}
        for v in self.variables:
            expanded.update(v.expand(expansion))

        def replace_all(match: "re.Match[str]") -> str:
            return expanded.get(match.groups()[0], "")

        var_by_orig = {v.original: v for v in self.variables}

        def _is_safe_default(val: variable.VariableValue) -> bool:
            if isinstance(val, bool) or not isinstance(
                val, (str, int, float)
            ):
                return False
            s = str(val)
            return bool(s) and "," not in s and "}" not in s and "{" not in s

        def _partial_expr(v: variable.URIVariable) -> str:
            op = v.operator
            op_str = op.value
            raw_list = v.original[len(op_str) :] if op_str else v.original
            raw_specs = raw_list.split(",")
            bound_flags = [
                (name in expansion and expansion[name] is not None)
                for name, _ in v.variables
            ]
            if not any(bound_flags):
                return f"{{{v.original}}}"
            if all(bound_flags):
                return expanded.get(v.original, "")

            # For operators where prefix == separator (/, ., ;, &), each
            # variable slot is independent and can be emitted in order.
            independent_ops = {
                variable.Operator.form_style_query_continuation,
                variable.Operator.path_segment,
                variable.Operator.label_with_dot_prefix,
                variable.Operator.path_style_parameter,
            }
            if op in independent_ops:
                parts: list[str] = []
                for spec, is_bound in zip(raw_specs, bound_flags):
                    if is_bound:
                        sub = variable.URIVariable(f"{op_str}{spec}")
                        parts.append(
                            sub.expand(expansion).get(sub.original, "")
                        )
                    else:
                        parts.append(f"{{{op_str}{spec}}}")
                return "".join(parts)

            # For '?' (prefix='?', separator='&'), expand any contiguous
            # leading bound variables directly and transition to '&' once a
            # non-empty query parameter has been emitted.
            out_parts: list[str] = []
            cur_op = op_str
            idx = 0
            if op == variable.Operator.form_style_query:
                while idx < len(v.variables) and bound_flags[idx]:
                    sub = variable.URIVariable(f"{cur_op}{raw_specs[idx]}")
                    part = sub.expand(expansion).get(sub.original, "")
                    if part:
                        out_parts.append(part)
                        cur_op = "&"
                    idx += 1
            if idx < len(v.variables):
                rebuilt: list[str] = []
                for j in range(idx, len(v.variables)):
                    name, _ = v.variables[j]
                    spec = raw_specs[j]
                    if bound_flags[j] and _is_safe_default(expansion[name]):
                        base_spec = spec.split("=", 1)[0]
                        rebuilt.append(f"{base_spec}={expansion[name]}")
                    else:
                        rebuilt.append(spec)
                joined = ",".join(rebuilt)
                out_parts.append(f"{{{cur_op}{joined}}}")
            return "".join(out_parts)

        def replace_partial(match: "re.Match[str]") -> str:
            match_group = match.groups()[0]
            v = var_by_orig.get(match_group)
            if v is not None:
                return _partial_expr(v)
            var = "{%s}" % match_group
            return expanded.get(match_group) or var

        replace_func = replace_partial if replace else replace_all

        return template_re.sub(replace_func, self.uri)

    def expand(
        self,
        var_dict: t.Optional[variable.VariableValueMapping] = None,
        **kwargs: variable.VariableValue,
    ) -> str:
        """Expand the template with the given parameters.

        :param dict var_dict: Optional dictionary with variables and values
        :param kwargs: Alternative way to pass arguments
        :returns: str

        Example::

            t = URITemplate('https://api.github.com{/end}')
            t.expand({'end': 'users'})
            t.expand(end='gists')

        .. note:: Passing values by both parts, may override values in
                  ``var_dict``. For example::

                      expand('https://{var}', {'var': 'val1'}, var='val2')

                  ``val2`` will be used instead of ``val1``.

        """
        return self._expand(_merge(var_dict, kwargs), False)

    def partial(
        self,
        var_dict: t.Optional[variable.VariableValueMapping] = None,
        **kwargs: variable.VariableValue,
    ) -> "URITemplate":
        """Partially expand the template with the given parameters.

        If all of the parameters for the template are not given, return a
        partially expanded template.

        :param dict var_dict: Optional dictionary with variables and values
        :param kwargs: Alternative way to pass arguments
        :returns: :class:`URITemplate`

        Example::

            t = URITemplate('https://api.github.com{/end}')
            t.partial()  # => URITemplate('https://api.github.com{/end}')

        """
        return URITemplate(self._expand(_merge(var_dict, kwargs), True))
