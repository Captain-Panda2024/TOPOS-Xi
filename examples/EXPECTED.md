# examples 期待結果（第0段実測、2026-12-21）

`python3 topos.py check examples/<file>` の現状の合否を固定した表。
テスト実体は `tests/test_examples.py`。失敗は「壊れている」と同義ではない。
分類: 意図的エラー例（検証器が不正を弾く）／実装側／例側／未確定。

| # | ファイル | check | 分類 | 理由 |
|---|---|---|---|---|
| 01 | quantum_basic | 成功 | — | Booleanは組み込み型。2026-12-21に検証のelif落下を修正 |
| 02 | euler_check | 失敗 | 意図的 | Topological Violation（Sphere X=2→Torus X=0） |
| 03 | recursion | 成功 | — | run終了0。入口がmain_flowのためmappingは実質未実行（例側の注意点） |
| 04 | scoping | 成功 | — | run終了0、Measurement出力1 |
| 05 | lambda | 成功 | — | run終了0、Measurement出力None（04と不整合、意味論未文書化） |
| 06 | match | 成功 | — | run終了0、case分岐、Measurement出力None |
| 07 | category_composition | 失敗 | 意図的＋例側 | invalid_compを弾く。正常例valid_compと同居しファイル全体が落ちる |
| 08 | categorical_errors | 失敗 | 意図的 | mismatch合成エラー |
| 09 | manifold_orientation | 成功 | — | 正しい例（Captain裁定2026-12-21）。path中の型名は状態列。Euler特性保存（0→0）、向き付け可能性は写像で変わり得る |
| 10 | product_spaces | 失敗 | 意図的 | Topological Violation（Euler特性保存検証が実働） |
| 11 | projections | 失敗 | 意図的＋例側 | invalid_projectionを弾く。正常な射影と同居 |
| 12 | product_properties | 失敗 | 意図的＋例側 | invalid_collapseを弾く。正常なbuild_torusと同居 |
| 13 | lexer_model | 成功 | — | run終了0 |
| 14 | real_lexer | 成功 | — | run終了0、ABC→A＋残りBC |
| 15 | lexer_position | 成功 | — | run終了0、列・行の進行 |
| 16 | bootstrap_lexer | 成功 | — | run終了0、NIL終了。トークンは全てUNKNOWN |
| 17 | vocabulary_lexer | 成功 | — | run終了0、ID/NUM/ID分類してNIL終了 |

成功11本・失敗6本。次段（言語核凍結）の前に、エラー例の分離
（examples/negative/）か期待失敗の明記形式が要る。
