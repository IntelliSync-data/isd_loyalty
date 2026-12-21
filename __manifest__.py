{
    'name': 'ISD Loyalty',
    'version': '19.0.1.0.0',
    'category': 'ISD Modules',
    'summary': 'Tích điểm, đổi quà cho mọi cửa hàng: màn hình quầy, trang của khách, API và webhook',
    'author': 'IntelliSyncData',
    'website': 'https://intellisyncdata.com',
    'license': 'LGPL-3',
    'depends': ['web'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/data.xml',
        'views/loyalty_views.xml',
        'views/config_views.xml',
        'views/menus.xml',
        'views/customer_templates.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'isd_loyalty/static/src/counter/*',
            'isd_loyalty/static/src/api_docs/*',
        ],
        'web.assets_tests': [
            'isd_loyalty/static/tests/tours/*.js',
        ],
    },
    'installable': True,
    'application': True,
}
