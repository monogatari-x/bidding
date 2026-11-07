from app.services.org_diagram import layout_org, validate_org_table


def test_distinct_parent_branches_do_not_share_a_connector_bus():
    block={'headers':['岗位','上级岗位'],'rows':[['项目负责人','无'],['设计负责人','项目负责人'],
        ['勘察负责人','项目负责人'],['水工','设计负责人'],['地质','勘察负责人']]}
    roles,depths=validate_org_table(block)
    _,_,positions,routes,mode=layout_org(roles,depths)
    assert mode=='tree'
    edges={(parent,child):points for parent,child,points in routes}
    assert set(edges)=={(parent,role) for role,parent in roles.items() if parent}
    design=edges[('设计负责人','水工')];survey=edges[('勘察负责人','地质')]
    assert max(x for x,_ in design)<min(x for x,_ in survey)
    assert design[0]==(positions['设计负责人'][0],positions['设计负责人'][1]+35)
    assert survey[-1]==(positions['地质'][0],positions['地质'][1]-35)


def test_many_siblings_use_readable_indented_tree_without_overlapping_boxes():
    roles={'负责人':''};roles.update({f'专业{n}':'负责人' for n in range(23)})
    depths={role:(1 if parent else 0) for role,parent in roles.items()}
    width,height,positions,routes,mode=layout_org(roles,depths)
    assert mode=='indented' and len(positions)==24 and len(routes)==23
    assert all(0<=x-150<x+150<=width and 0<y-35<y+35<height for x,y in positions.values())
    assert len({y for _,y in positions.values()})==24


def test_deep_chain_is_not_rendered_as_an_unreadably_wide_strip():
    roles={f'岗位{n}':(f'岗位{n-1}' if n else '') for n in range(24)}
    depths={role:n for n,role in enumerate(roles)}
    width,height,positions,routes,mode=layout_org(roles,depths)
    assert mode=='indented' and width==1120 and len(routes)==23
    assert max(x+150 for x,_ in positions.values())<=width
