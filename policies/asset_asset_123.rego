package assets.asset_asset_123

default allow = false

allow if {
    has_required_role
}

allow if {
    is_allowed_user
}

has_required_role if {
    some role in input.jwt.realm_access.roles
    role in ["admin"]
}

is_allowed_user if {
    input.jwt.preferred_username in ["user1"]
}
