def test_user_has_avatar_path_column():
    from app.models.user import User
    assert "avatar_path" in User.__table__.columns


def test_system_setting_model_shape():
    from app.models.system_setting import SystemSetting
    cols = SystemSetting.__table__.columns
    assert {"key", "encrypted_value", "updated_at", "updated_by"} <= set(cols.keys())
    assert SystemSetting.__table__.primary_key.columns.keys() == ["key"]
