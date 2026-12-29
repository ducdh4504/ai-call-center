# AAU public tool catalog

Live discovery returned 32 names from AAU Bot MCP 3.1.0 over protocol 2025-06-18. The gateway offers nine voice tools with local descriptions and a reduced argument schema. Raw server descriptions are external data and are not inserted into the voice prompt.

| Approved name | Public use | Voice argument fields |
| --- | --- | --- |
| `aau_match_academy_by_goal` | Match study goals to an academy | goal_or_interest |
| `aau_list_programs_by_academy` | List programs in an academy | academy_name |
| `aau_get_program_roadmap_and_levels` | Describe curriculum stages | course_name_or_code |
| `aau_lookup_tuition` | Standard program or level tuition | course_name, course_code, group_code, level_name |
| `aau_lookup_admissions` | Public entry-stage admissions | course_name, course_code, level_name, city, district |
| `aau_query_course_knowledge` | Curriculum, learning scope and credentials | course_name, course_code, group_code, aspect |
| `aau_discover_courses_by_topic` | Public program search | topic, city |
| `aau_query_structural_knowledge` | Academic structure and public policies | topic, query |
| `aau_query_consult_playbooks` | Consultation guidance as reference data | situation, academy_slug, course_code, query |

The server also advertised 16 aliases. They use the same names as the nine approved and seven withheld tools without the `aau_` prefix, except that the admissions alias is `lookup_admissions_v2`. The discovered `aau_show_course_media` is omitted from voice mode. Discovered `aau_register_consultation_lead`, `aau_manage_session_memory`, `aau_extract_call_context`, `aau_inspect_turn_debug`, `aau_inspect_session_memory`, and `aau_browse_kb_tree` remain disabled alongside all aliases. Resource reads, customer records, and remote mutations have no execution route.

Structural topic and playbook situation are validated against the advertised enums. For example, use `credential_framework` for public credentials and `orientation` for study guidance. The gateway requests standard mode for course knowledge and voice mode for the other tools that advertise it. It limits course discovery and playbook requests to five entries.

The catalog is evidence of discovery. Read-only execution and the model's ability to use a result are tracked separately in [acceptance](MCP_V040_ACCEPTANCE.md).
