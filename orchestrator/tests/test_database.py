from app.database.migrate import checksum, list_migrations, render_migration
from app.database.password import hash_password, verify_password
from app.database.seed import load_seed_documents

# Gravados pela versão em Node. Bancos existentes dependem dos dois.
NODE_CHECKSUM = "67b1d7502093089e1c2e3a953ba50522ba7dcd485b5e2706f9a2243c3a712294"
NODE_PASSWORD_HASH = (
    "scrypt$N=16384,r=8,p=1$d0d18cd8a4f9dd68d0a6c52025fa5ce2$"
    "ae4c98228524b6c835d189d1950895e1eda55dea9822a6cbfb64065bb9b2a36a"
    "8c22422513254d39ef3bf8264eed17d53f4ddf9ddacec9b55fee8013ecef30ce"
)


def test_migration_checksum_matches_node():
    assert list_migrations() == ["001_initial_schema.sql"]
    assert checksum(render_migration("001_initial_schema.sql", 768)) == NODE_CHECKSUM


def test_accepts_password_hashed_by_node():
    assert verify_password("s3nha-de-teste", NODE_PASSWORD_HASH)
    assert not verify_password("outra", NODE_PASSWORD_HASH)
    assert verify_password("abc", hash_password("abc"))


def test_seed_has_persona_and_knowledge_documents():
    kinds = [item["doc_type"] for item in load_seed_documents()]

    assert kinds == ["persona", "knowledge", "knowledge", "knowledge"]
