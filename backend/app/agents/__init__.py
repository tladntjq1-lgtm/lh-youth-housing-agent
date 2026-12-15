"""Deep Agents 서브에이전트 (#14 공고 조사·자격 판정, #16 조정자·일정 서류 정리).

중간 파일은 var/agent_files 아래에 둔다 (에이전트에게는 / 로 보인다).
- /profiles/{user_id}.json                   판정할 프로필
- /notices/{pan_id}-v{version}/rules.json    공고 조사 결과: 원문 인용이 붙은 판정 규칙
- /notices/{pan_id}-v{version}/rejected.json 원문 확인에 실패해 버린 항목
- /decisions/{user_id}/{pan_id}-v{version}.json  자격 판정 결과 (Decision)
"""
