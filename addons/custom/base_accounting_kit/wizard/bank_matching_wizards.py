# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class KitBankSetPartnerWizard(models.TransientModel):
    _name = 'kit.bank.set.partner.wizard'
    _description = 'Set Partner on Bank Transaction'

    statement_line_id = fields.Many2one(
        'account.bank.statement.line', string='Transaction',
        required=True, ondelete='cascade',
    )
    partner_id = fields.Many2one('res.partner', string='Partner', required=True)
    amount = fields.Monetary(
        related='statement_line_id.amount', currency_field='currency_id',
        readonly=True,
    )
    currency_id = fields.Many2one(
        related='statement_line_id.currency_id', readonly=True,
    )
    payment_ref = fields.Char(
        related='statement_line_id.payment_ref', string='Label', readonly=True,
    )

    def action_set_partner(self):
        self.ensure_one()
        self.statement_line_id.partner_id = self.partner_id
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_set_partner_and_book(self):
        self.ensure_one()
        line = self.statement_line_id
        line.partner_id = self.partner_id
        return line.action_book_partner_receivable_payable()


class KitBankSetAccountWizard(models.TransientModel):
    _name = 'kit.bank.set.account.wizard'
    _description = 'Set Counterpart Account on Bank Transaction'

    statement_line_id = fields.Many2one(
        'account.bank.statement.line', string='Transaction',
        required=True, ondelete='cascade',
    )
    company_id = fields.Many2one(
        related='statement_line_id.company_id', readonly=True,
    )
    currency_id = fields.Many2one(
        related='statement_line_id.currency_id', readonly=True,
    )
    amount = fields.Monetary(
        related='statement_line_id.amount', currency_field='currency_id',
        readonly=True,
    )
    payment_ref = fields.Char(
        related='statement_line_id.payment_ref', string='Label', readonly=True,
    )
    partner_id = fields.Many2one(
        'res.partner', string='Partner',
    )
    account_id = fields.Many2one(
        'account.account', string='Account', required=True,
        check_company=True,
    )
    tax_ids = fields.Many2many('account.tax', string='Taxes', check_company=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        line_id = res.get('statement_line_id') or self.env.context.get('default_statement_line_id')
        if line_id:
            line = self.env['account.bank.statement.line'].browse(line_id)
            if line.exists():
                if not res.get('partner_id') and line.partner_id:
                    res['partner_id'] = line.partner_id.id
                if not res.get('account_id') and line.account_id:
                    res['account_id'] = line.account_id.id
        return res

    def action_set_account(self):
        self.ensure_one()
        line = self.statement_line_id
        vals = {
            'account_id': self.account_id.id,
            'tax_ids': [(6, 0, self.tax_ids.ids)],
        }
        if self.partner_id:
            vals['partner_id'] = self.partner_id.id
        line.write(vals)
        if line.is_reconciled:
            line.action_undo_reconciliation()
        line._apply_manual_operation(self.account_id)
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}


class KitBankReconcileMatchWizard(models.TransientModel):
    _name = 'kit.bank.reconcile.match.wizard'
    _description = 'Search: Journal Items to Match'

    statement_line_id = fields.Many2one(
        'account.bank.statement.line', string='Transaction',
        required=True, ondelete='cascade',
    )
    company_id = fields.Many2one(
        related='statement_line_id.company_id', readonly=True,
    )
    currency_id = fields.Many2one(
        related='statement_line_id.currency_id', readonly=True,
    )
    date = fields.Date(related='statement_line_id.date', readonly=True)
    payment_ref = fields.Char(related='statement_line_id.payment_ref', readonly=True)
    partner_id = fields.Many2one(related='statement_line_id.partner_id', readonly=True)
    amount = fields.Monetary(
        related='statement_line_id.amount', currency_field='currency_id',
        readonly=True,
    )
    search_query = fields.Char(string='Search')
    line_ids = fields.One2many(
        'kit.bank.reconcile.match.line', 'wizard_id',
        string='Journal Items to Match',
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        line_id = res.get('statement_line_id') or self.env.context.get('default_statement_line_id')
        if line_id and 'line_ids' in fields_list:
            stmt_line = self.env['account.bank.statement.line'].browse(line_id)
            if stmt_line.exists():
                res['line_ids'] = self._build_candidate_commands(stmt_line)
        return res

    def _build_candidate_commands(self, stmt_line, query=None):
        domain = [
            ('parent_state', '=', 'posted'),
            ('reconciled', '=', False),
            ('account_id.reconcile', '=', True),
            ('company_id', '=', stmt_line.company_id.id),
            ('move_id', '!=', stmt_line.move_id.id),
            ('amount_residual', '!=', 0.0),
        ]
        if query:
            domain += [
                '|', '|', '|',
                ('move_id.name', 'ilike', query),
                ('partner_id.name', 'ilike', query),
                ('name', 'ilike', query),
                ('account_id.name', 'ilike', query),
            ]
        # Prioritize matching partner first, then most recent open items
        amls = self.env['account.move.line'].search(domain, order='date desc, id desc', limit=80)
        if stmt_line.partner_id:
            partner_amls = amls.filtered(lambda l: l.partner_id == stmt_line.partner_id)
            other_amls = amls - partner_amls
            amls = partner_amls | other_amls
        return [
            (0, 0, {
                'move_line_id': aml.id,
                'selected': False,
            })
            for aml in amls
        ]

    @api.onchange('search_query')
    def _onchange_search_query(self):
        if not self.statement_line_id:
            return
        self.line_ids = [(5, 0, 0)] + self._build_candidate_commands(
            self.statement_line_id, query=(self.search_query or '').strip()
        )

    def action_reconcile_selected(self):
        self.ensure_one()
        selected_lines = self.line_ids.filtered('selected').mapped('move_line_id')
        if not selected_lines:
            raise UserError(_("Please select at least one journal item to reconcile."))
        stmt_line = self.statement_line_id
        # Preserve any already-matched journal items on partial reconciliations
        _liq, _susp, other_lines = stmt_line._seek_for_lines()
        existing_counterparts = (
            other_lines.matched_debit_ids.debit_move_id |
            other_lines.matched_credit_ids.credit_move_id
        ) - other_lines
        all_to_match = (existing_counterparts | selected_lines)
        if existing_counterparts or stmt_line.is_reconciled:
            stmt_line.action_undo_reconciliation()
        partners = all_to_match.mapped('partner_id')
        if not stmt_line.partner_id and len(partners) == 1:
            stmt_line.partner_id = partners
        stmt_line._reconcile_items([(aml, None) for aml in all_to_match])
        stmt_line.invalidate_recordset(['is_reconciled', 'reconciled_info_badge'])
        message = (
            _("Reconciled with %s.", stmt_line.reconciled_info_badge)
            if stmt_line.reconciled_info_badge
            else _("Transaction reconciled.")
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Reconciliation Applied"),
                'message': message,
                'type': 'success' if stmt_line.is_reconciled else 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }


class KitBankReconcileMatchLine(models.TransientModel):
    _name = 'kit.bank.reconcile.match.line'
    _description = 'Candidate Journal Item for Bank Matching'

    wizard_id = fields.Many2one(
        'kit.bank.reconcile.match.wizard', required=True, ondelete='cascade',
    )
    selected = fields.Boolean(string='Select', default=False)
    move_line_id = fields.Many2one('account.move.line', string='Journal Item', required=True)
    date = fields.Date(related='move_line_id.date', readonly=True)
    move_id = fields.Many2one(related='move_line_id.move_id', string='Journal Entry', readonly=True)
    partner_id = fields.Many2one(related='move_line_id.partner_id', string='Partner', readonly=True)
    name = fields.Text(related='move_line_id.name', string='Description', readonly=True)
    account_id = fields.Many2one(related='move_line_id.account_id', string='Account', readonly=True)
    currency_id = fields.Many2one(related='move_line_id.company_currency_id', readonly=True)
    amount_residual = fields.Monetary(
        related='move_line_id.amount_residual', string='Amount Due',
        currency_field='currency_id', readonly=True,
    )

    def action_view_move(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.move_id.id,
            'views': [(False, 'form')],
            'target': 'current',
        }
