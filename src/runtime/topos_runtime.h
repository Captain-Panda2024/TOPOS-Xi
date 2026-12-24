#ifndef TOPOS_RUNTIME_H
#define TOPOS_RUNTIME_H

#include <ctype.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define TOPOS_MAX_DEPTH 10

typedef enum {
    TOPOS_NONE = 0,
    TOPOS_BOOL,
    TOPOS_NUMBER,
    TOPOS_INT,
    TOPOS_STRING,
    TOPOS_PAIR,
    TOPOS_POSITION,
    TOPOS_QUBIT
} ToposKind;

typedef struct ToposValue ToposValue;
typedef struct ToposPair ToposPair;
typedef struct ToposPosition ToposPosition;
typedef struct ToposQubit ToposQubit;

struct ToposValue {
    ToposKind kind;
    union {
        int boolean;
        double number;
        long long integer;
        const char *str;
        ToposPair *pair;
        ToposPosition *pos;
        ToposQubit *qubit;
    } as;
};

struct ToposPair {
    ToposValue left;
    ToposValue right;
};

struct ToposPosition {
    ToposValue line;
    ToposValue column;
    ToposValue offset;
};

struct ToposQubit {
    double alpha_re;
    double alpha_im;
    double beta_re;
    double beta_im;
    int is_complex;
    int measured;
    char last_result;
};

typedef struct {
    const char *name;
    ToposValue value;
} ToposBinding;

typedef struct {
    ToposBinding *items;
    size_t len;
    size_t cap;
} ToposScope;

typedef struct {
    int space_id; /* owning container id (space or shape) */
    const char *name;
    const char *qualified_name;
    const char *type_name;
    ToposValue *slot;
} ToposSpaceProp;

typedef union ToposAllocHeader {
    union ToposAllocHeader *next;
    double align_d;
    long long align_ll;
    void *align_p;
} ToposAllocHeader;

typedef struct {
    ToposAllocHeader *allocs;
    ToposScope *scopes;
    size_t scope_len;
    size_t scope_cap;
    ToposSpaceProp *space_props;
    size_t space_prop_len;
    size_t space_prop_cap;
    int current_space;
} ToposRuntime;

typedef struct {
    char *data;
    size_t len;
    size_t cap;
} ToposBuf;

static inline void topos_oom(void) {
    fprintf(stderr, "RuntimeError: Out of memory\n");
    exit(1);
}

static inline void *topos_alloc(ToposRuntime *rt, size_t size) {
    ToposAllocHeader *hdr = (ToposAllocHeader *)malloc(sizeof(ToposAllocHeader) + size);
    if (!hdr) topos_oom();
    hdr->next = rt->allocs;
    rt->allocs = hdr;
    return (void *)(hdr + 1);
}

static inline void topos_buf_init(ToposBuf *b) {
    b->cap = 64;
    b->len = 0;
    b->data = (char *)malloc(b->cap);
    if (!b->data) topos_oom();
    b->data[0] = '\0';
}

static inline void topos_buf_free(ToposBuf *b) {
    free(b->data);
    b->data = NULL;
    b->len = 0;
    b->cap = 0;
}

static inline void topos_buf_reserve(ToposBuf *b, size_t extra) {
    size_t need = b->len + extra + 1;
    if (need <= b->cap) return;
    size_t new_cap = b->cap ? b->cap : 64;
    while (new_cap < need) new_cap *= 2;
    char *p = (char *)realloc(b->data, new_cap);
    if (!p) topos_oom();
    b->data = p;
    b->cap = new_cap;
}

static inline void topos_buf_append_n(ToposBuf *b, const char *s, size_t n) {
    if (n == 0) return;
    topos_buf_reserve(b, n);
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}

static inline void topos_buf_append(ToposBuf *b, const char *s) {
    if (!s) return;
    topos_buf_append_n(b, s, strlen(s));
}

static inline void topos_buf_append_char(ToposBuf *b, char c) {
    topos_buf_reserve(b, 1);
    b->data[b->len++] = c;
    b->data[b->len] = '\0';
}

static inline ToposValue topos_none(void) {
    ToposValue v;
    v.kind = TOPOS_NONE;
    v.as.integer = 0;
    return v;
}

static inline ToposValue topos_bool(int b) {
    ToposValue v;
    v.kind = TOPOS_BOOL;
    v.as.boolean = b ? 1 : 0;
    return v;
}

static inline ToposValue topos_number(double x) {
    ToposValue v;
    v.kind = TOPOS_NUMBER;
    v.as.number = x;
    return v;
}

static inline ToposValue topos_int(long long x) {
    ToposValue v;
    v.kind = TOPOS_INT;
    v.as.integer = x;
    return v;
}

static inline ToposValue topos_str_n(ToposRuntime *rt, const char *s, size_t n) {
    char *copy = (char *)topos_alloc(rt, n + 1);
    if (n > 0) memcpy(copy, s, n);
    copy[n] = '\0';
    ToposValue v;
    v.kind = TOPOS_STRING;
    v.as.str = copy;
    return v;
}

static inline ToposValue topos_str(ToposRuntime *rt, const char *s) {
    if (!s) s = "";
    return topos_str_n(rt, s, strlen(s));
}

static inline ToposValue topos_pair(ToposRuntime *rt, ToposValue left, ToposValue right) {
    ToposPair *p = (ToposPair *)topos_alloc(rt, sizeof(ToposPair));
    p->left = left;
    p->right = right;
    ToposValue v;
    v.kind = TOPOS_PAIR;
    v.as.pair = p;
    return v;
}

static inline ToposValue topos_position(ToposRuntime *rt, ToposValue line, ToposValue col, ToposValue off) {
    ToposPosition *p = (ToposPosition *)topos_alloc(rt, sizeof(ToposPosition));
    p->line = line;
    p->column = col;
    p->offset = off;
    ToposValue v;
    v.kind = TOPOS_POSITION;
    v.as.pos = p;
    return v;
}

static inline ToposValue topos_qubit_init(ToposRuntime *rt, ToposValue default_val) {
    ToposQubit *q = (ToposQubit *)topos_alloc(rt, sizeof(ToposQubit));
    q->measured = 0;
    q->last_result = 0;
    if (default_val.kind == TOPOS_STRING &&
        (strcmp(default_val.as.str, "\"0\"") == 0 || strcmp(default_val.as.str, "0") == 0)) {
        q->alpha_re = 1.0;
        q->alpha_im = 0.0;
        q->beta_re = 0.0;
        q->beta_im = 0.0;
        q->is_complex = 0;
    } else if (default_val.kind == TOPOS_STRING &&
               (strcmp(default_val.as.str, "\"1\"") == 0 || strcmp(default_val.as.str, "1") == 0)) {
        q->alpha_re = 0.0;
        q->alpha_im = 0.0;
        q->beta_re = 1.0;
        q->beta_im = 0.0;
        q->is_complex = 0;
    } else {
        double amp = 1.0 / sqrt(2.0);
        q->alpha_re = amp;
        q->alpha_im = 0.0;
        q->beta_re = amp;
        q->beta_im = 0.0;
        q->is_complex = 1;
    }
    ToposValue v;
    v.kind = TOPOS_QUBIT;
    v.as.qubit = q;
    return v;
}

static inline char topos_qubit_measure(ToposQubit *q) {
    double prob0 = q->alpha_re * q->alpha_re + q->alpha_im * q->alpha_im;
    double r = (double)rand() / ((double)RAND_MAX + 1.0);
    q->measured = 1;
    if (r < prob0) {
        q->last_result = '0';
        q->alpha_re = 1.0;
        q->alpha_im = 0.0;
        q->beta_re = 0.0;
        q->beta_im = 0.0;
    } else {
        q->last_result = '1';
        q->alpha_re = 0.0;
        q->alpha_im = 0.0;
        q->beta_re = 1.0;
        q->beta_im = 0.0;
    }
    q->is_complex = 0;
    return q->last_result;
}

static inline void topos_format_double(ToposBuf *b, double x) {
    char tmp[64];
    if (isnan(x)) {
        topos_buf_append(b, "nan");
        return;
    }
    if (isinf(x)) {
        topos_buf_append(b, x < 0 ? "-inf" : "inf");
        return;
    }
    if (x == 0.0) {
        x = 0.0;
    }
    snprintf(tmp, sizeof(tmp), "%.15g", x);
    topos_buf_append(b, tmp);
}

static inline void topos_format_repr_str(ToposBuf *b, const char *s) {
    int has_sq = (strchr(s, '\'') != NULL);
    int has_dq = (strchr(s, '"') != NULL);
    char quote = (has_sq && !has_dq) ? '"' : '\'';
    topos_buf_append_char(b, quote);
    for (const char *p = s; *p; ++p) {
        char c = *p;
        if (c == '\\') {
            topos_buf_append(b, "\\\\");
        } else if (c == '\n') {
            topos_buf_append(b, "\\n");
        } else if (c == '\r') {
            topos_buf_append(b, "\\r");
        } else if (c == '\t') {
            topos_buf_append(b, "\\t");
        } else if (c == quote) {
            topos_buf_append_char(b, '\\');
            topos_buf_append_char(b, quote);
        } else {
            topos_buf_append_char(b, c);
        }
    }
    topos_buf_append_char(b, quote);
}

static inline void topos_format_qubit(ToposBuf *b, const ToposQubit *q) {
    if (q->measured) {
        topos_buf_append_char(b, q->last_result);
        return;
    }
    char tmp[128];
    if (q->is_complex) {
        snprintf(
            tmp, sizeof(tmp),
            "%.2f%+.2fj|0> + %.2f%+.2fj|1>",
            q->alpha_re, q->alpha_im, q->beta_re, q->beta_im
        );
    } else {
        snprintf(tmp, sizeof(tmp), "%.2f|0> + %.2f|1>", q->alpha_re, q->beta_re);
    }
    topos_buf_append(b, tmp);
}

static inline void topos_format_str(ToposBuf *b, ToposValue v);
static inline void topos_format_repr(ToposBuf *b, ToposValue v);

static inline void topos_format_position(ToposBuf *b, const ToposPosition *pos) {
    topos_buf_append(b, "{'line': ");
    topos_format_repr(b, pos->line);
    topos_buf_append(b, ", 'column': ");
    topos_format_repr(b, pos->column);
    topos_buf_append(b, ", 'offset': ");
    topos_format_repr(b, pos->offset);
    topos_buf_append_char(b, '}');
}

static inline void topos_format_pair(ToposBuf *b, const ToposPair *pair) {
    topos_buf_append_char(b, '(');
    topos_format_str(b, pair->left);
    topos_buf_append(b, ", ");
    topos_format_str(b, pair->right);
    topos_buf_append_char(b, ')');
}

static inline void topos_format_str(ToposBuf *b, ToposValue v) {
    char tmp[64];
    switch (v.kind) {
        case TOPOS_NONE:
            topos_buf_append(b, "None");
            break;
        case TOPOS_BOOL:
            topos_buf_append(b, v.as.boolean ? "True" : "False");
            break;
        case TOPOS_NUMBER:
            topos_format_double(b, v.as.number);
            break;
        case TOPOS_INT:
            snprintf(tmp, sizeof(tmp), "%lld", v.as.integer);
            topos_buf_append(b, tmp);
            break;
        case TOPOS_STRING:
            topos_buf_append(b, v.as.str);
            break;
        case TOPOS_PAIR:
            topos_format_pair(b, v.as.pair);
            break;
        case TOPOS_POSITION:
            topos_format_position(b, v.as.pos);
            break;
        case TOPOS_QUBIT:
            topos_format_qubit(b, v.as.qubit);
            break;
    }
}

static inline void topos_format_repr(ToposBuf *b, ToposValue v) {
    if (v.kind == TOPOS_STRING) {
        topos_format_repr_str(b, v.as.str);
    } else {
        topos_format_str(b, v);
    }
}

static inline const char *topos_value_to_cstr(ToposRuntime *rt, ToposValue v) {
    ToposBuf b;
    topos_buf_init(&b);
    topos_format_str(&b, v);
    ToposValue sv = topos_str_n(rt, b.data, b.len);
    topos_buf_free(&b);
    return sv.as.str;
}

static inline const char *topos_strip_dquotes(ToposRuntime *rt, const char *s) {
    size_t len = strlen(s);
    size_t start = 0;
    while (start < len && s[start] == '"') start++;
    while (len > start && s[len - 1] == '"') len--;
    return topos_str_n(rt, s + start, len - start).as.str;
}

static inline void topos_print_str(ToposValue v) {
    ToposBuf b;
    topos_buf_init(&b);
    topos_format_str(&b, v);
    fputs(b.data, stdout);
    topos_buf_free(&b);
}

static inline int topos_parse_double(const char *s, double *out) {
    if (!s) return 0;
    while (isspace((unsigned char)*s)) s++;
    if (*s == '\0') return 0;
    char *end = NULL;
    double val = strtod(s, &end);
    if (end == s) return 0;
    while (isspace((unsigned char)*end)) end++;
    if (*end != '\0') return 0;
    *out = val;
    return 1;
}

static inline int topos_to_double(ToposValue v, double *out) {
    switch (v.kind) {
        case TOPOS_NUMBER:
            *out = v.as.number;
            return 1;
        case TOPOS_INT:
            *out = (double)v.as.integer;
            return 1;
        case TOPOS_BOOL:
            *out = v.as.boolean ? 1.0 : 0.0;
            return 1;
        case TOPOS_STRING:
            return topos_parse_double(v.as.str, out);
        default:
            return 0;
    }
}

static inline ToposValue topos_coerce_property(ToposRuntime *rt, const char *type_name, ToposValue val) {
    if (!type_name) return val;
    if (strcmp(type_name, "Qubit") == 0) {
        return topos_qubit_init(rt, val);
    }
    if (strcmp(type_name, "Number") == 0) {
        if (val.kind != TOPOS_BOOL) {
            double d = 0.0;
            if (topos_to_double(val, &d)) {
                return topos_number(d);
            }
        }
        return val;
    }
    if (strcmp(type_name, "Boolean") == 0) {
        if (val.kind == TOPOS_BOOL) return val;
        int is_true = (val.kind == TOPOS_STRING && strcmp(val.as.str, "true") == 0);
        return topos_bool(is_true);
    }
    if (strcmp(type_name, "String") == 0) {
        const char *s = topos_value_to_cstr(rt, val);
        return topos_str(rt, topos_strip_dquotes(rt, s));
    }
    return val;
}

static inline void topos_scope_push(ToposRuntime *rt) {
    if (rt->scope_len >= rt->scope_cap) {
        size_t new_cap = rt->scope_cap ? rt->scope_cap * 2 : 16;
        ToposScope *p = (ToposScope *)realloc(rt->scopes, new_cap * sizeof(ToposScope));
        if (!p) topos_oom();
        rt->scopes = p;
        rt->scope_cap = new_cap;
    }
    ToposScope *s = &rt->scopes[rt->scope_len++];
    s->items = NULL;
    s->len = 0;
    s->cap = 0;
}

static inline void topos_scope_pop(ToposRuntime *rt) {
    if (rt->scope_len == 0) return;
    ToposScope *s = &rt->scopes[--rt->scope_len];
    free(s->items);
    s->items = NULL;
    s->len = 0;
    s->cap = 0;
}

static inline void topos_scope_set(ToposRuntime *rt, const char *name, ToposValue val) {
    if (rt->scope_len == 0) topos_scope_push(rt);
    ToposScope *s = &rt->scopes[rt->scope_len - 1];
    for (size_t i = 0; i < s->len; ++i) {
        if (strcmp(s->items[i].name, name) == 0) {
            s->items[i].value = val;
            return;
        }
    }
    if (s->len >= s->cap) {
        size_t new_cap = s->cap ? s->cap * 2 : 8;
        ToposBinding *p = (ToposBinding *)realloc(s->items, new_cap * sizeof(ToposBinding));
        if (!p) topos_oom();
        s->items = p;
        s->cap = new_cap;
    }
    s->items[s->len].name = name;
    s->items[s->len].value = val;
    s->len++;
}

static inline void topos_register_space_prop(
    ToposRuntime *rt,
    int space_id,
    const char *name,
    const char *qualified_name,
    const char *type_name,
    ToposValue *slot
) {
    if (rt->space_prop_len >= rt->space_prop_cap) {
        size_t new_cap = rt->space_prop_cap ? rt->space_prop_cap * 2 : 16;
        ToposSpaceProp *p = (ToposSpaceProp *)realloc(
            rt->space_props, new_cap * sizeof(ToposSpaceProp)
        );
        if (!p) topos_oom();
        rt->space_props = p;
        rt->space_prop_cap = new_cap;
    }
    rt->space_props[rt->space_prop_len].space_id = space_id;
    rt->space_props[rt->space_prop_len].name = name;
    rt->space_props[rt->space_prop_len].qualified_name = qualified_name;
    rt->space_props[rt->space_prop_len].type_name = type_name;
    rt->space_props[rt->space_prop_len].slot = slot;
    rt->space_prop_len++;
}

static inline void topos_step_update_prop(
    ToposRuntime *rt,
    const char *target,
    ToposValue new_val,
    ToposValue cv,
    int depth
) {
    if (rt->current_space >= 0 && target) {
        int is_qual = (strchr(target, '.') != NULL);
        for (size_t i = 0; i < rt->space_prop_len; ++i) {
            ToposSpaceProp *sp = &rt->space_props[i];
            if (sp->space_id != rt->current_space) continue;
            const char *cmp = is_qual ? sp->qualified_name : sp->name;
            if (strcmp(cmp, target) == 0) {
                ToposValue coerced = topos_coerce_property(rt, sp->type_name, new_val);
                ToposValue old_val = *(sp->slot);
                *(sp->slot) = coerced;
                for (int k = 0; k < depth + 1; ++k) fputs("  ", stdout);
                printf("  [Update] %s: ", sp->qualified_name);
                topos_print_str(old_val);
                fputs(" -> ", stdout);
                topos_print_str(coerced);
                putchar('\n');
                for (int k = 0; k < depth + 1; ++k) fputs("  ", stdout);
                printf("  -> Step: %s := ", sp->name);
                topos_print_str(coerced);
                fputs(" (out: ", stdout);
                topos_print_str(cv);
                fputs(")\n", stdout);
                return;
            }
        }
    }
    const char *display = target ? strrchr(target, '.') : NULL;
    display = display ? (display + 1) : (target ? target : "");
    for (int k = 0; k < depth + 1; ++k) fputs("  ", stdout);
    printf("  -> Step: %s := ", display);
    topos_print_str(new_val);
    fputs(" (out: ", stdout);
    topos_print_str(cv);
    fputs(")\n", stdout);
}

static inline ToposValue topos_resolve_var(ToposRuntime *rt, const char *name) {
    if (!name) return topos_none();
    /* Qualified property name: only accessible within its owning container (space or shape) */
    if (strchr(name, '.') != NULL) {
        if (rt->current_space >= 0) {
            for (size_t i = 0; i < rt->space_prop_len; ++i) {
                if (rt->space_props[i].space_id == rt->current_space &&
                    strcmp(rt->space_props[i].qualified_name, name) == 0) {
                    return *rt->space_props[i].slot;
                }
            }
        }
        return topos_none();
    }
    /* Local name: check ONLY the current local frame (no scope-chain walk) */
    if (rt->scope_len > 0) {
        ToposScope *s = &rt->scopes[rt->scope_len - 1];
        for (size_t j = 0; j < s->len; ++j) {
            if (strcmp(s->items[j].name, name) == 0) {
                return s->items[j].value;
            }
        }
    }
    /* Owning container (space or shape) properties ONLY (no cross-container walk) */
    if (rt->current_space >= 0) {
        for (size_t i = 0; i < rt->space_prop_len; ++i) {
            if (rt->space_props[i].space_id == rt->current_space &&
                strcmp(rt->space_props[i].name, name) == 0) {
                return *rt->space_props[i].slot;
            }
        }
    }
    return topos_none();
}

static inline ToposValue topos_eval_ident_or_lit(ToposRuntime *rt, const char *s) {
    ToposValue v = topos_resolve_var(rt, s);
    if (v.kind != TOPOS_NONE) return v;
    if (strcmp(s, "true") == 0) return topos_bool(1);
    if (strcmp(s, "false") == 0) return topos_bool(0);
    return topos_str(rt, s);
}

static inline void topos_runtime_init(ToposRuntime *rt) {
    rt->allocs = NULL;
    rt->scopes = NULL;
    rt->scope_len = 0;
    rt->scope_cap = 0;
    rt->space_props = NULL;
    rt->space_prop_len = 0;
    rt->space_prop_cap = 0;
    rt->current_space = -1;
    void *heap_probe = malloc(16);
    uintptr_t h_addr = (uintptr_t)heap_probe;
    free(heap_probe);
    uintptr_t s_addr = (uintptr_t)rt;
    uint32_t seed = (uint32_t)time(NULL)
                  ^ (uint32_t)clock()
                  ^ (uint32_t)(s_addr ^ (s_addr >> 12) ^ (s_addr >> 24))
                  ^ (uint32_t)(h_addr ^ (h_addr >> 12) ^ (h_addr >> 24));
    seed ^= seed >> 16;
    seed *= 0x85ebca6bU;
    seed ^= seed >> 13;
    seed *= 0xc2b2ae35U;
    seed ^= seed >> 16;
    srand((unsigned int)seed);
    (void)rand();
    topos_scope_push(rt);
}

static inline void topos_runtime_destroy(ToposRuntime *rt) {
    while (rt->scope_len > 0) {
        topos_scope_pop(rt);
    }
    free(rt->scopes);
    rt->scopes = NULL;
    rt->scope_cap = 0;
    free(rt->space_props);
    rt->space_props = NULL;
    rt->space_prop_len = 0;
    rt->space_prop_cap = 0;
    ToposAllocHeader *cur = rt->allocs;
    while (cur) {
        ToposAllocHeader *next = cur->next;
        free(cur);
        cur = next;
    }
    rt->allocs = NULL;
}

static inline void topos_print_indent(int level) {
    for (int i = 0; i < level; ++i) {
        fputs("  ", stdout);
    }
}

static inline void topos_check_depth(int depth) {
    if (depth > TOPOS_MAX_DEPTH) {
        fprintf(stderr, "RuntimeError: Recursion depth exceeded: %d\n", depth);
        exit(1);
    }
}

static inline void topos_print_init(const char *prop_name, ToposValue val) {
    printf("  [Init] Property '%s' set to: ", prop_name);
    topos_print_str(val);
    putchar('\n');
}

static inline void topos_print_exec(const char *map_name, int depth) {
    topos_print_indent(depth + 1);
    printf("[Exec] Mapping '%s' (Depth %d):\n", map_name, depth);
}

static inline void topos_print_step(int depth, const char *step_name, ToposValue cv) {
    topos_print_indent(depth + 1);
    printf("  -> Step: %s (out: ", step_name);
    topos_print_str(cv);
    fputs(")\n", stdout);
}

static inline void topos_print_match(int depth, const char *case_str) {
    topos_print_indent(depth + 1);
    printf("    [Match] Case '%s' matched!\n", case_str);
}

static inline ToposValue topos_arg_fst(ToposValue v) {
    return (v.kind == TOPOS_PAIR) ? v.as.pair->left : v;
}

static inline ToposValue topos_arg_snd(ToposValue v) {
    return (v.kind == TOPOS_PAIR) ? v.as.pair->right : v;
}

static inline ToposValue topos_step_fst(ToposValue cv, int depth) {
    if (cv.kind == TOPOS_PAIR) {
        return cv.as.pair->left;
    }
    topos_print_indent(depth + 1);
    fputs("  [Error] fst on non-pair: ", stdout);
    topos_print_str(cv);
    putchar('\n');
    return cv;
}

static inline ToposValue topos_step_snd(ToposValue cv, int depth) {
    if (cv.kind == TOPOS_PAIR) {
        return cv.as.pair->right;
    }
    topos_print_indent(depth + 1);
    fputs("  [Error] snd on non-pair: ", stdout);
    topos_print_str(cv);
    putchar('\n');
    return cv;
}

static inline ToposValue topos_step_measurement(ToposRuntime *rt, ToposValue cv) {
    if (cv.kind == TOPOS_QUBIT) {
        char res = topos_qubit_measure(cv.as.qubit);
        return topos_str(rt, res == '0' ? "0" : "1");
    }
    if (rt->current_space >= 0) {
        for (size_t i = 0; i < rt->space_prop_len; ++i) {
            if (rt->space_props[i].space_id == rt->current_space) {
                ToposValue *slot = rt->space_props[i].slot;
                if (slot && slot->kind == TOPOS_QUBIT) {
                    topos_qubit_measure(slot->as.qubit);
                }
            }
        }
    }
    return cv;
}

static inline ToposValue topos_ext_token(ToposRuntime *rt, const ToposValue *args, int argc) {
    ToposBuf b;
    topos_buf_init(&b);
    topos_buf_append(&b, "TOKEN(");
    if (argc == 2) {
        topos_format_str(&b, args[0]);
        topos_buf_append(&b, ": ");
        topos_format_str(&b, args[1]);
    } else if (argc >= 1) {
        topos_format_str(&b, args[0]);
    }
    topos_buf_append_char(&b, ')');
    ToposValue res = topos_str_n(rt, b.data, b.len);
    topos_buf_free(&b);
    return res;
}

static inline ToposValue topos_ext_init_pos(ToposRuntime *rt, const ToposValue *args, int argc) {
    if (argc >= 3) {
        return topos_position(rt, args[0], args[1], args[2]);
    }
    return topos_position(rt, topos_int(1), topos_int(0), topos_int(0));
}

static inline ToposValue topos_ext_read_char(ToposRuntime *rt, const ToposValue *args, int argc) {
    if (argc < 1) {
        return topos_pair(rt, topos_str(rt, ""), topos_str(rt, ""));
    }
    const char *s = topos_value_to_cstr(rt, args[0]);
    if (s[0] != '\0') {
        return topos_pair(rt, topos_str(rt, s + 1), topos_str_n(rt, s, 1));
    }
    return topos_pair(rt, topos_str(rt, ""), topos_str(rt, ""));
}

static inline ToposValue topos_ext_advance_pos(ToposRuntime *rt, const ToposValue *args, int argc) {
    if (argc >= 1 && args[0].kind == TOPOS_PAIR) {
        ToposValue pos = args[0].as.pair->left;
        ToposValue ch_val = args[0].as.pair->right;
        const char *ch_raw = topos_value_to_cstr(rt, ch_val);
        const char *ch = topos_strip_dquotes(rt, ch_raw);

        if (pos.kind == TOPOS_POSITION) {
            ToposPosition *p = pos.as.pos;
            ToposValue new_line = p->line;
            ToposValue new_col = p->column;
            double off_d = 0.0;
            topos_to_double(p->offset, &off_d);
            ToposValue new_off = topos_number(off_d + 1.0);
            if (strcmp(ch, "\\n") == 0 || strcmp(ch, "\n") == 0) {
                double line_d = 1.0;
                topos_to_double(p->line, &line_d);
                new_line = topos_number(line_d + 1.0);
                new_col = topos_int(0);
            } else {
                double col_d = 0.0;
                topos_to_double(p->column, &col_d);
                new_col = topos_number(col_d + 1.0);
            }
            return topos_position(rt, new_line, new_col, new_off);
        }
        double d = 0.0;
        if (topos_to_double(pos, &d)) {
            return topos_number(d + 1.0);
        }
    }
    return topos_int(0);
}

static inline const char *topos_match_val_to_cstr(ToposRuntime *rt, ToposValue val) {
    if (val.kind == TOPOS_BOOL) {
        return val.as.boolean ? "true" : "false";
    }
    const char *raw = topos_value_to_cstr(rt, val);
    return topos_strip_dquotes(rt, raw);
}

static inline const char *topos_match_resolve(ToposRuntime *rt, const char *target, ToposValue cv) {
    ToposValue val = topos_resolve_var(rt, target);
    if (val.kind == TOPOS_NONE) {
        if (strcmp(target, "fst") == 0 && cv.kind == TOPOS_PAIR) {
            val = cv.as.pair->left;
        } else if (strcmp(target, "snd") == 0 && cv.kind == TOPOS_PAIR) {
            val = cv.as.pair->right;
        }
    }
    return topos_match_val_to_cstr(rt, val);
}

static inline int topos_match_select(const char *tv, const char *const *patterns, int count) {
    for (int i = 0; i < count; ++i) {
        if (strcmp(tv, patterns[i]) == 0 || strcmp(patterns[i], "_") == 0) {
            return i;
        }
    }
    return -1;
}

static inline void topos_inv_fail(const char *text, int line, int col, const char *detail) {
    fflush(stdout);
    if (detail && detail[0] != '\0') {
        fprintf(stderr, "[Invariant] Violation: %s at %d:%d (%s)\n", text, line, col, detail);
    } else {
        fprintf(stderr, "[Invariant] Violation: %s at %d:%d\n", text, line, col);
    }
    exit(1);
}

static inline int topos_inv_to_double(ToposValue v, double *out) {
    double d = 0.0;
    switch (v.kind) {
        case TOPOS_NUMBER:
            d = v.as.number;
            break;
        case TOPOS_INT:
            d = (double)v.as.integer;
            break;
        case TOPOS_STRING:
            if (!topos_parse_double(v.as.str, &d)) return 0;
            break;
        default:
            return 0;
    }
    if (isnan(d)) return 0;
    *out = d;
    return 1;
}

static inline double topos_num_operand(ToposValue v, const char *op, int line, int col) {
    double d = 0.0;
    if (!topos_inv_to_double(v, &d)) {
        fflush(stdout);
        fprintf(
            stderr,
            "RuntimeError: [Numeric] Evaluation Error: non-numeric operand for '%s' at %d:%d\n",
            op, line, col
        );
        exit(1);
    }
    return d;
}

static inline ToposValue topos_num_binop(ToposValue lv, char op, ToposValue rv, int line, int col) {
    char op_s[2];
    op_s[0] = op;
    op_s[1] = '\0';
    double lf = topos_num_operand(lv, op_s, line, col);
    double rf = topos_num_operand(rv, op_s, line, col);
    double res = 0.0;
    if (op == '+') {
        res = lf + rf;
    } else if (op == '-') {
        res = lf - rf;
    } else if (op == '*') {
        res = lf * rf;
    } else if (op == '/') {
        if (rf == 0.0) {
            fflush(stdout);
            fprintf(stderr, "RuntimeError: [Numeric] Division by zero at %d:%d\n", line, col);
            exit(1);
        }
        res = lf / rf;
    }
    if (!isfinite(res)) {
        fflush(stdout);
        fprintf(
            stderr,
            "RuntimeError: [Numeric] Arithmetic overflow (non-finite result) at %d:%d\n",
            line, col
        );
        exit(1);
    }
    if (res == 0.0) {
        res = 0.0;
    }
    return topos_number(res);
}

static inline ToposValue topos_num_neg(ToposValue v, int line, int col) {
    double d = topos_num_operand(v, "-", line, col);
    double res = -d;
    if (!isfinite(res)) {
        fflush(stdout);
        fprintf(
            stderr,
            "RuntimeError: [Numeric] Arithmetic overflow (non-finite result) at %d:%d\n",
            line, col
        );
        exit(1);
    }
    if (res == 0.0) {
        res = 0.0;
    }
    return topos_number(res);
}

static inline int topos_inv_value_eq(ToposRuntime *rt, ToposValue a, ToposValue b) {
    if (a.kind == TOPOS_QUBIT) {
        a = topos_str(rt, topos_value_to_cstr(rt, a));
    }
    if (b.kind == TOPOS_QUBIT) {
        b = topos_str(rt, topos_value_to_cstr(rt, b));
    }
    if (a.kind != b.kind) {
        return 0;
    }
    switch (a.kind) {
        case TOPOS_NONE:
            return 1;
        case TOPOS_BOOL:
            return a.as.boolean == b.as.boolean;
        case TOPOS_NUMBER:
            return a.as.number == b.as.number;
        case TOPOS_INT:
            return a.as.integer == b.as.integer;
        case TOPOS_STRING:
            return strcmp(a.as.str, b.as.str) == 0;
        case TOPOS_PAIR:
            return topos_inv_value_eq(rt, a.as.pair->left, b.as.pair->left)
                && topos_inv_value_eq(rt, a.as.pair->right, b.as.pair->right);
        case TOPOS_POSITION:
            return topos_inv_value_eq(rt, a.as.pos->line, b.as.pos->line)
                && topos_inv_value_eq(rt, a.as.pos->column, b.as.pos->column)
                && topos_inv_value_eq(rt, a.as.pos->offset, b.as.pos->offset);
        default:
            return 0;
    }
}

static inline ToposValue topos_cmp_op(
    ToposRuntime *rt,
    ToposValue lv,
    const char *op,
    ToposValue rv,
    int line,
    int col
) {
    double lf = 0.0, rf = 0.0;
    int lok = topos_inv_to_double(lv, &lf);
    int rok = topos_inv_to_double(rv, &rf);
    if (strcmp(op, "<") == 0 || strcmp(op, ">") == 0
        || strcmp(op, "<=") == 0 || strcmp(op, ">=") == 0) {
        if (!lok || !rok) {
            fflush(stdout);
            fprintf(
                stderr,
                "RuntimeError: [Comparison] Evaluation Error: non-numeric operand for '%s' at %d:%d\n",
                op, line, col
            );
            exit(1);
        }
        if (strcmp(op, "<") == 0) return topos_bool(lf < rf);
        if (strcmp(op, ">") == 0) return topos_bool(lf > rf);
        if (strcmp(op, "<=") == 0) return topos_bool(lf <= rf);
        return topos_bool(lf >= rf);
    }
    if (strcmp(op, "=") == 0 || strcmp(op, "!=") == 0) {
        int eq;
        if (lok && rok) {
            eq = (lf == rf);
        } else {
            eq = topos_inv_value_eq(rt, lv, rv);
        }
        return topos_bool(strcmp(op, "=") == 0 ? eq : !eq);
    }
    fflush(stdout);
    fprintf(
        stderr,
        "RuntimeError: [Comparison] Unknown operator '%s' at %d:%d\n",
        op, line, col
    );
    exit(1);
}

static inline void topos_inv_check_cmp(
    ToposRuntime *rt,
    ToposValue lv,
    const char *op,
    ToposValue rv,
    const char *text,
    int line,
    int col
) {
    double lf = 0.0, rf = 0.0;
    int lok = topos_inv_to_double(lv, &lf);
    int rok = topos_inv_to_double(rv, &rf);
    if (lok && rok) {
        int ok = 0;
        if (strcmp(op, "<") == 0) ok = (lf < rf);
        else if (strcmp(op, ">") == 0) ok = (lf > rf);
        else if (strcmp(op, "=") == 0) ok = (lf == rf);
        else if (strcmp(op, "<=") == 0) ok = (lf <= rf);
        else if (strcmp(op, ">=") == 0) ok = (lf >= rf);
        else if (strcmp(op, "!=") == 0) ok = (lf != rf);
        if (!ok) {
            topos_inv_fail(text, line, col, NULL);
        }
        return;
    }
    if (strcmp(op, "=") == 0) {
        if (!topos_inv_value_eq(rt, lv, rv)) {
            topos_inv_fail(text, line, col, NULL);
        }
        return;
    }
    if (strcmp(op, "!=") == 0) {
        if (topos_inv_value_eq(rt, lv, rv)) {
            topos_inv_fail(text, line, col, NULL);
        }
        return;
    }
    topos_inv_fail(text, line, col, "evaluation error: non-numeric operand");
}

static inline int topos_inv_pos_field(ToposValue pos_val, const char *field, ToposValue *out) {
    if (pos_val.kind != TOPOS_POSITION || !field) return 0;
    if (strcmp(field, "line") == 0) {
        *out = pos_val.as.pos->line;
        return 1;
    }
    if (strcmp(field, "column") == 0) {
        *out = pos_val.as.pos->column;
        return 1;
    }
    if (strcmp(field, "offset") == 0) {
        *out = pos_val.as.pos->offset;
        return 1;
    }
    return 0;
}

static inline void topos_inv_check_monotonic(
    ToposRuntime *rt,
    const char *var_name,
    const char *field_name,
    int *initialized,
    double *prev_val,
    const char *text,
    int line,
    int col
) {
    ToposValue v = topos_resolve_var(rt, var_name);
    if (v.kind == TOPOS_NONE) {
        topos_inv_fail(text, line, col, "evaluation error: unresolved variable");
    }
    if (field_name && field_name[0] != '\0') {
        ToposValue fv;
        if (!topos_inv_pos_field(v, field_name, &fv)) {
            topos_inv_fail(text, line, col, "evaluation error: missing position field");
        }
        v = fv;
    }
    double cur = 0.0;
    if (!topos_inv_to_double(v, &cur)) {
        topos_inv_fail(text, line, col, "evaluation error: non-numeric value");
    }
    if (!*initialized) {
        *initialized = 1;
        *prev_val = cur;
        return;
    }
    double prev = *prev_val;
    *prev_val = cur;
    if (cur < prev) {
        topos_inv_fail(text, line, col, NULL);
    }
}

#endif /* TOPOS_RUNTIME_H */
